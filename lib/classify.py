"""
Put every GPU job into a spend bucket (and a customer, for customer work), cheapest method first:

  1. registry   the job's run_id is in the run registry                      -> take it, no model call
  2. rule       a tag_map pattern matches one of the job's tags             -> take it, no model call
  3. cache      an earlier close already classified this exact tag set      -> reuse it
  4. jev        ask Jev two choice questions (bucket, customer); accept when its probability
                is at or above classifier.threshold
  5. llm        only for jobs Jev left below the threshold (or couldn't answer): ask an LLM with
                more context; accept when its confidence is at or above classifier.llm_min_confidence
  6. unallocated  nothing confident enough: shown on the Classification tab for a person to fix

Jobs are classified once per distinct tag set (namespace, job name, project, submitter, run, cluster),
not per row, so a month of logs costs a few hundred calls at most.

Modes for jev and llm: live (real API), simulated (deterministic stand-in for the example data,
clearly labelled in every output), off (skip the step).
"""

import fnmatch
import hashlib
import json
import os
import re
import urllib.error
import urllib.request
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

import pandas as pd

from . import contract as C

OUT_COLS = C.TAG_FIELDS + ["signature", "tag_key", "gpu_hours", "bucket", "customer", "team", "method", "confidence",
                           "jev_bucket", "jev_customer", "jev_probability", "llm_bucket", "llm_customer",
                           "llm_confidence", "reason", "needs_review", "model_cost_usd"]


def _norm(v):
    return "" if v is None or (isinstance(v, float) and pd.isna(v)) else str(v).strip()


def tag_key(job):
    """The join key between usage rows and classifications (same expression as sql/10_usage.sql)."""
    return "|".join(_norm(job.get(f)).lower() for f in C.TAG_FIELDS)


def signature(job):
    return hashlib.sha1(tag_key(job).encode()).hexdigest()[:16]


# ------------------------------------------------------------------ context
class Context:
    def __init__(self, con, cfg):
        q = lambda s: con.execute(s).df()  # noqa: E731
        self.cfg = cfg.get("classifier") or {}
        self.threshold = float(self.cfg.get("threshold", 0.80))
        self.llm_min = float(self.cfg.get("llm_min_confidence", 0.60))
        reg = q("SELECT run_id, bucket, customer, team FROM src_run_registry WHERE run_id IS NOT NULL")
        self.registry = {_norm(r.run_id).lower(): r for r in reg.itertuples()}
        self.rules = list(q("SELECT field, pattern, bucket, customer, team FROM src_tag_map WHERE pattern IS NOT NULL").itertuples())
        cust = q("SELECT customer, display_name, aliases FROM src_customers WHERE customer IS NOT NULL")
        self.customers = {}
        for r in cust.itertuples():
            self.customers[r.customer] = {"name": _norm(r.display_name) or r.customer,
                                          "aliases": [a.strip().lower() for a in _norm(r.aliases).replace(",", ";").split(";") if a.strip()]}
        for (c,) in con.execute("""SELECT DISTINCT customer FROM (SELECT customer FROM src_run_registry UNION ALL
                                   SELECT customer FROM src_tag_map UNION ALL SELECT customer FROM src_customer_revenue)
                                   WHERE customer IS NOT NULL""").fetchall():
            self.customers.setdefault(c, {"name": c, "aliases": []})
        self.team_default = (cfg.get("teams") or {}).get("default_by_bucket") or {}

    def bad_bucket(self, b):
        return _norm(b).lower() not in C.CLASSIFIABLE


# ------------------------------------------------------------------ steps 1-2
def by_registry(job, ctx):
    r = ctx.registry.get(_norm(job.get("run_id")).lower())
    if r is None or ctx.bad_bucket(r.bucket):
        return None
    return dict(bucket=r.bucket.lower(), customer=_norm(r.customer).lower(), team=_norm(r.team), method="registry",
                confidence=1.0, reason=f"run_id {job['run_id']} is in the run registry")


def by_rule(job, ctx):
    for r in ctx.rules:
        fields = C.TAG_FIELDS if r.field in (None, "any") else [r.field]
        for f in fields:
            v = _norm(job.get(f))
            if v and fnmatch.fnmatch(v.lower(), _norm(r.pattern).lower()):
                if ctx.bad_bucket(r.bucket):
                    continue
                return dict(bucket=r.bucket.lower(), customer=_norm(r.customer).lower(), team=_norm(r.team), method="rule",
                            confidence=1.0, reason=f"tag_map: {f} matches '{r.pattern}'")
    return None


# ------------------------------------------------------------------ Jev
POLICY = ("Customer work (post-training, inference, evals for a named customer) is cost of revenue. Research, "
          "internal evals and platform work are R&D. A job is customer work only if its tags tie it to a customer; "
          "a researcher's experiment with no customer named is research.")


def jev_questions(ctx):
    return {
        "bucket": {"type": "choice",
                   "instructions": "Which spend bucket does this GPU job belong to, under the company's policy?",
                   "criteria": {b: C.BUCKETS[b][2] for b in C.CLASSIFIABLE}},
        "customer": {"type": "choice",
                     "instructions": "If this job is work for a customer, which customer? If it is internal work, answer none.",
                     "criteria": {**{c: f"{v['name']}" + (f" (also tagged as: {', '.join(v['aliases'])})" if v["aliases"] else "")
                                     for c, v in ctx.customers.items()}, "none": "Internal work, no customer"}},
    }


def jev_state(job, history):
    return {"company": "AI research lab that post-trains, evaluates and serves models for its customers",
            "job": {f: _norm(job.get(f)) for f in C.TAG_FIELDS + ["provider", "gpu_type"]} | {"gpu_hours": round(job["gpu_hours"], 1)},
            "same_submitter_history": history, "policy": POLICY}


def _answer(raw, qid):
    """System One answers: {qid: {choice, probability}} or a list with names. Returns (choice, probability)."""
    if isinstance(raw, list):
        raw = {a.get("name") or a.get("id"): a for a in raw if isinstance(a, dict)}
    a = (raw or {}).get(qid) or {}
    choice = a.get("choice")
    p = a.get("probability", a.get("confidence"))
    probs = a.get("probabilities") or a.get("distribution")
    if p is None and isinstance(probs, dict) and choice in probs:
        p = probs[choice]
    return (str(choice).lower() if choice is not None else None), (float(p) if p is not None else None)


def _post(url, payload, headers, timeout=60):
    req = urllib.request.Request(url, data=json.dumps(payload).encode(), method="POST",
                                 headers={"Content-Type": "application/json", **headers})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"HTTP {e.code}: {e.read().decode(errors='replace')[:200]}") from None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
        raise RuntimeError(f"request failed: {e}") from None


def jev_live(job, ctx, history):
    jc = ctx.cfg.get("jev") or {}
    key = os.environ.get(jc.get("api_key_env", "JEV_API_KEY"))
    if not key:
        raise RuntimeError(f"set {jc.get('api_key_env', 'JEV_API_KEY')} or use classifier.jev.mode: simulated")
    body = _post(jc.get("url", "https://api.typesafe.ai/v1/systemone"),
                 {"model": jc.get("model", "jev-latest"), "state": jev_state(job, history), "questions": jev_questions(ctx)},
                 {"Authorization": f"Bearer {key}"})
    b, pb = _answer(body.get("answers"), "bucket")
    c, pc = _answer(body.get("answers"), "customer")
    tin = (body.get("usage") or {}).get("input_tokens", 0) or 0
    return dict(bucket=b, customer=c, p_bucket=pb, p_customer=pc,
                cost=tin / 1e6 * float(jc.get("price_per_mtok", 0.042)))


# ------------------------------------------------------------------ LLM fallback
LLM_SYSTEM = ("You classify GPU jobs at an AI research lab for the monthly compute close. Use only the evidence given. "
              "If you cannot tell which customer a customer job is for, say so with low confidence rather than guess. "
              "Reply with JSON only: {\"bucket\": <one bucket key>, \"customer\": <customer key or \"none\">, "
              "\"confidence\": <0-1>, \"reason\": <one sentence>}.")


def llm_live(job, ctx, history, jev):
    lc = ctx.cfg.get("llm") or {}
    key = os.environ.get(lc.get("api_key_env", "ANTHROPIC_API_KEY"))
    if not key:
        raise RuntimeError(f"set {lc.get('api_key_env', 'ANTHROPIC_API_KEY')} or use classifier.llm.mode: simulated")
    prompt = json.dumps({"job": jev_state(job, history)["job"], "same_submitter_history": history,
                         "buckets": {b: C.BUCKETS[b][2] for b in C.CLASSIFIABLE},
                         "customers": {c: v for c, v in ctx.customers.items()}, "policy": POLICY,
                         "first_pass": {"bucket": jev.get("bucket"), "probability": jev.get("p_bucket")} if jev else None},
                        indent=1)
    body = _post(lc.get("url", "https://api.anthropic.com/v1/messages"),
                 {"model": lc.get("model", "claude-haiku-4-5"), "max_tokens": 300, "system": LLM_SYSTEM,
                  "messages": [{"role": "user", "content": prompt}]},
                 {"x-api-key": key, "anthropic-version": "2023-06-01"})
    text = "".join(p.get("text", "") for p in body.get("content", []) if isinstance(p, dict))
    m = re.search(r"\{.*\}", text, re.S)
    out = json.loads(m.group(0)) if m else {}
    u = body.get("usage") or {}
    cost = (u.get("input_tokens", 0) * float(lc.get("price_in_per_mtok", 1.0))
            + u.get("output_tokens", 0) * float(lc.get("price_out_per_mtok", 5.0))) / 1e6
    return dict(bucket=_norm(out.get("bucket")).lower() or None, customer=_norm(out.get("customer")).lower() or None,
                confidence=float(out.get("confidence") or 0), reason=_norm(out.get("reason")), cost=cost)


# ------------------------------------------------------------------ simulated stand-ins (example data only)
KEYWORDS = {
    "customer_post_training": ["pt", "sft", "rl", "cl", "finetune", "train"],
    "customer_inference": ["serve", "serving", "prod", "deploy", "inference"],
    "customer_evals": ["eval", "grader", "grade"],
    "research_training": ["ablation", "sweep", "gs1", "research", "pretrain"],
    "research_evals": ["bench", "benchmark", "evals"],
    "platform_dev": ["ci", "staging", "notebook", "tmp", "loadtest", "platform", "dev"],
}


def _tokens(job):
    return set(t for f in ("job_name", "namespace", "project_tag") for t in re.split(r"[-_/.\s]+", _norm(job.get(f)).lower()) if t)


def _find_customer(tokens, ctx):
    for c, v in ctx.customers.items():
        if c in tokens or tokens & set(v["aliases"]):
            return c
    return None


def jev_simulated(job, ctx, history):
    tok = _tokens(job)
    cust = _find_customer(tok, ctx)
    score = {b: 0.15 for b in C.CLASSIFIABLE}
    for b, kws in KEYWORDS.items():
        score[b] += sum(1.0 for k in kws if k in tok)
    if cust:
        for b in C.CUSTOMER_BUCKETS:
            score[b] += 1.5
    else:
        for b in C.CUSTOMER_BUCKETS:
            score[b] *= 0.3
    import math
    ex = {k: math.exp(2.0 * v) for k, v in score.items()}  # softmax: a clear keyword match dominates
    b = max(score, key=score.get)
    pb = ex[b] / sum(ex.values())
    pc = 0.95 if cust else (0.9 if b not in C.CUSTOMER_BUCKETS else 0.2)
    return dict(bucket=b, customer=cust or "none", p_bucket=round(pb, 3), p_customer=pc, cost=0.0)


def llm_simulated(job, ctx, history, jev):
    hist = Counter(h["bucket"] for h in history)
    tok = _tokens(job)
    if {"notebook", "tmp"} & tok:
        return dict(bucket="platform_dev", customer="none", confidence=0.85, cost=0.0,
                    reason="simulated: a temporary interactive notebook is development work")
    if not hist:
        return dict(bucket=jev.get("bucket") if jev else None, customer="none", confidence=0.25, cost=0.0,
                    reason="simulated: no submitter and no tag ties this job to a project or customer")
    top, n = hist.most_common(1)[0]
    share = n / sum(hist.values())
    if top in C.CUSTOMER_BUCKETS:
        custs = Counter(h["customer"] for h in history if h["customer"])
        return dict(bucket=top, customer="none", confidence=0.4, cost=0.0,
                    reason=f"simulated: {job['submitted_by']} mostly does customer work ({', '.join(custs)}), "
                           "but nothing in the tags says which customer this is for")
    return dict(bucket=top, customer="none", confidence=round(0.55 + 0.35 * share, 2), cost=0.0,
                reason=f"simulated: {job['submitted_by']}'s other jobs are {share:.0%} {C.BUCKETS[top][0].lower()}; "
                       "a sandbox experiment with no customer tag is research")


# ------------------------------------------------------------------ main
def _cache_load(path):
    if path and os.path.exists(path):
        df = pd.read_csv(path, dtype=str, keep_default_na=False)
        return {r["signature"]: r for r in df.to_dict("records")}
    return {}


def classify(con, cfg, cache_path=None, verbose=True):
    say = print if verbose else (lambda *a, **k: None)
    ctx = Context(con, cfg)
    jc, lc = ctx.cfg.get("jev") or {}, ctx.cfg.get("llm") or {}
    jev_mode, llm_mode = jc.get("mode", "simulated"), lc.get("mode", "simulated")
    cols = ", ".join(C.TAG_FIELDS)
    jobs = con.execute(f"""SELECT {cols}, MAX(provider) AS provider, MAX(gpu_type) AS gpu_type, SUM(gpu_hours) AS gpu_hours
                           FROM src_compute_usage GROUP BY {cols} ORDER BY gpu_hours DESC""").df()
    jobs = [{k: _norm(v) if k != "gpu_hours" else float(v or 0) for k, v in r.items()} for r in jobs.to_dict("records")]
    cache = _cache_load(cache_path)
    res = {}
    for j in jobs:
        sig = signature(j)
        r = by_registry(j, ctx) or by_rule(j, ctx)
        if r is None and sig in cache and cache[sig].get("method") in ("jev", "llm") and cache[sig].get("bucket") in C.CLASSIFIABLE:
            c = cache[sig]
            r = {k: c.get(k, "") for k in OUT_COLS if k in c}
            r["confidence"] = float(c.get("confidence") or 0)
            r["method"] = c["method"]
            r["reason"] = "cached from an earlier close: " + c.get("reason", "")
            r["model_cost_usd"] = 0.0
        res[sig] = r

    # history of resolved jobs per submitter, given to Jev / the LLM as context
    history = defaultdict(list)
    for j in jobs:
        r = res[signature(j)]
        if r and j["submitted_by"]:
            history[j["submitted_by"]].append({"job_name": j["job_name"], "namespace": j["namespace"],
                                               "bucket": r["bucket"], "customer": r.get("customer") or ""})
    hist = lambda j: history.get(j["submitted_by"], [])[:8]  # noqa: E731

    todo = [j for j in jobs if res[signature(j)] is None]
    say(f"Classifier: {len(jobs)} distinct tag sets; {len(jobs) - len(todo)} placed by registry, rules or cache; "
        f"{len(todo)} go to Jev ({jev_mode}).")

    def run_jev(j):
        if jev_mode == "off":
            return None
        try:
            return (jev_live if jev_mode == "live" else jev_simulated)(j, ctx, hist(j))
        except RuntimeError as e:
            return {"error": str(e)}

    with ThreadPoolExecutor(max_workers=int(jc.get("concurrency", 8))) as ex:
        jev_out = dict(zip([signature(j) for j in todo], ex.map(run_jev, todo)))

    def accept_jev(jv):
        if not jv or "error" in jv or jv.get("bucket") not in C.CLASSIFIABLE or jv.get("p_bucket") is None:
            return False
        p = jv["p_bucket"]
        if jv["bucket"] in C.CUSTOMER_BUCKETS:
            if jv.get("customer") in (None, "none") or jv["customer"] not in ctx.customers:
                return False
            p = min(p, jv.get("p_customer") if jv.get("p_customer") is not None else 0)
        return p >= ctx.threshold

    low = [j for j in todo if not accept_jev(jev_out[signature(j)])]
    say(f"Jev placed {len(todo) - len(low)}; {len(low)} below the {ctx.threshold:.0%} threshold go to the LLM ({llm_mode}).")

    def run_llm(j):
        if llm_mode == "off":
            return None
        jv = jev_out[signature(j)]
        try:
            return (llm_live if llm_mode == "live" else llm_simulated)(j, ctx, hist(j), jv if jv and "error" not in jv else None)
        except (RuntimeError, ValueError) as e:
            return {"error": str(e)}

    with ThreadPoolExecutor(max_workers=int(lc.get("concurrency", 4))) as ex:
        llm_out = dict(zip([signature(j) for j in low], ex.map(run_llm, low)))

    tag = lambda mode: "" if mode == "live" else " (simulated)"  # noqa: E731
    for j in todo:
        sig = signature(j)
        jv, lv = jev_out.get(sig) or {}, llm_out.get(sig) or {}
        base = dict(jev_bucket=jv.get("bucket"), jev_customer=jv.get("customer"),
                    jev_probability=min(x for x in (jv.get("p_bucket"), jv.get("p_customer") if jv.get("bucket") in C.CUSTOMER_BUCKETS else 1) if x is not None)
                    if jv.get("p_bucket") is not None else None,
                    llm_bucket=lv.get("bucket"), llm_customer=lv.get("customer"), llm_confidence=lv.get("confidence"),
                    model_cost_usd=(jv.get("cost") or 0) + (lv.get("cost") or 0))
        if sig not in llm_out:
            res[sig] = dict(base, bucket=jv["bucket"], customer="" if jv["customer"] == "none" else jv["customer"],
                            method="jev", confidence=base["jev_probability"],
                            reason=f"Jev{tag(jev_mode)}: {base['jev_probability']:.0%} sure")
            continue
        ok = (lv and "error" not in lv and lv.get("bucket") in C.CLASSIFIABLE and lv.get("confidence", 0) >= ctx.llm_min
              and (lv["bucket"] not in C.CUSTOMER_BUCKETS or lv.get("customer") in ctx.customers))
        why_jev = (f"Jev{tag(jev_mode)} {base['jev_probability']:.0%} on {jv.get('bucket')}" if base["jev_probability"] is not None
                   else f"Jev: {jv.get('error', 'no answer')}")
        if ok:
            res[sig] = dict(base, bucket=lv["bucket"], customer="" if lv["customer"] == "none" else lv["customer"],
                            method="llm", confidence=lv["confidence"],
                            reason=f"{why_jev}, below threshold. LLM{tag(llm_mode)}: {lv.get('reason', '')}")
        else:
            res[sig] = dict(base, bucket="unallocated", customer="", method="unallocated", confidence=0.0,
                            reason=f"{why_jev}. LLM{tag(llm_mode)}: " + (lv.get("error") or lv.get("reason") or "not run"))

    # team: rule/registry team, else the submitter's usual team, else the bucket's default
    sub_team = defaultdict(Counter)
    for j in jobs:
        r = res[signature(j)]
        if r.get("team") and j["submitted_by"]:
            sub_team[j["submitted_by"]][r["team"]] += 1
    rows = []
    for j in jobs:
        sig = signature(j)
        r = dict(res[sig])
        if not r.get("team"):
            r["team"] = (sub_team[j["submitted_by"]].most_common(1)[0][0] if sub_team.get(j["submitted_by"])
                         else ctx.team_default.get(r["bucket"], "unassigned"))
        r["needs_review"] = r["method"] == "unallocated" or (r["method"] == "llm" and float(r["confidence"] or 0) < ctx.threshold)
        rows.append({**{f: j[f] for f in C.TAG_FIELDS}, "signature": sig, "tag_key": tag_key(j), "gpu_hours": j["gpu_hours"],
                     **{k: r.get(k) for k in OUT_COLS if k not in C.TAG_FIELDS + ["signature", "tag_key", "gpu_hours"]}})
    df = pd.DataFrame(rows, columns=OUT_COLS)
    df = df.groupby("tag_key", as_index=False, sort=False).agg(
        {**{c: "first" for c in OUT_COLS if c not in ("tag_key", "gpu_hours")}, "gpu_hours": "sum"})[OUT_COLS]
    df["customer"] = df["customer"].fillna("").str.lower()
    df["model_cost_usd"] = pd.to_numeric(df["model_cost_usd"], errors="coerce").fillna(0.0)
    df["confidence"] = pd.to_numeric(df["confidence"], errors="coerce")
    if cache_path:
        keep = df[df["method"].isin(["jev", "llm"])]
        old = pd.DataFrame(list(cache.values())) if cache else pd.DataFrame(columns=OUT_COLS)
        merged = pd.concat([old[~old["signature"].isin(keep["signature"])] if len(old) else old, keep])
        merged.to_csv(cache_path, index=False)
    counts = df["method"].value_counts().to_dict()
    say("Classified: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    con.register("df_job_class", df)
    con.execute("CREATE OR REPLACE TABLE job_class AS SELECT * FROM df_job_class")
    return df
