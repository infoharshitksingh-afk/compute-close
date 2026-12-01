#!/usr/bin/env python3
"""
Generate SYNTHETIC example data for a compute close: a research lab that buys GPU time from three
fictional providers and spends it on customer post-training, customer inference, evals, research
and platform work. Every company, customer, person and number here is made up.

Writes examples/data/*.csv. Planted problems the close should catch (all in the data, on purpose):
  1. Northbeam bills the reserved H100s at $2.18/hr in Nov; the contract says $2.10.
  2. Cobalt's Nov invoice has an overage line for 1,800 GPU-hours that were never metered.
  3. Cobalt's usage export is missing 2026-10-17 (a failed export, not a quiet day).
  4. One day of Stratus usage (2026-11-12) was exported twice.
  5. The Meridian post-training run started 2026-11-03 runs 40% over its planned GPU-hours.
  6. Research training spend runs over budget in Nov.
  7. The Northbeam H100 contract's notice deadline falls in early Dec 2026.
  8. Quantfin's booked Nov revenue is ~9% below what its token usage bills at list price less discount.
  9. GPT-6 Astra grader tokens resold to Meridian cost more from the vendor than Meridian is billed;
     Ferrous's 35% design-partner discount also applies to resold Gemini tokens, so those lose money too.
Customer usage is priced with Trajectory's PUBLIC list prices (reference/trajectory_pricing.csv); the token
volumes behind them are synthetic.
And jobs whose tags no rule matches, for the Jev -> LLM classifier to sort out.
"""

import csv
import random
from datetime import date, timedelta
from pathlib import Path

OUT = Path(__file__).resolve().parent / "data"
START, END = date(2025, 11, 1), date(2026, 11, 30)
rng = random.Random(20261203)


def days(a, b):
    d = a
    while d <= b:
        yield d
        d += timedelta(days=1)


def month(d):
    return date(d.year, d.month, 1)


def month_last(m):
    return date(m.year + (m.month == 12), m.month % 12 + 1, 1) - timedelta(days=1)


def months_between(a, b):
    return (b.year - a.year) * 12 + b.month - a.month


# ------------------------------------------------------------------ reference data
CUSTOMERS = [  # id, display name, aliases, onboarded (the last two numbers are unused: revenue now comes from token usage)
    ("lexora", "Lexora Legal AI", "lex", date(2025, 11, 1), 170_000, 290_000),
    ("meridian", "Meridian Health", "mrd;meridian-health", date(2026, 1, 1), 70_000, 185_000),
    ("quantfin", "Quantfin Research", "qf", date(2026, 3, 1), 55_000, 135_000),
    ("beacon", "Beacon Support", "bcn", date(2026, 6, 1), 45_000, 80_000),
    ("ferrous", "Ferrous Robotics", "fe;ferro", date(2026, 9, 1), 30_000, 65_000),
]
# Base model each customer trains / serves, the third-party grader it uses, its discount, and the
# list revenue it generates per GPU-hour of its own jobs (synthetic throughput).
ECON = {
    "lexora": ("qwen/qwen3.5-397b-a17b", "anthropic/claude-sonnet-5.5", 0.10, 4.6),
    "meridian": ("nvidia/nvidia-nemotron-3-ultra-550b-a55b-bf16", "openai/gpt-6-astra", 0.0, 4.4),
    "quantfin": ("deepseek-ai/deepseek-v4.1-flash", "openai/gpt-6-sol", 0.05, 4.0),
    "beacon": ("qwen/qwen3.6-35b-a3b", "openai/gpt-6-luna", 0.0, 2.7),
    "ferrous": ("z-ai/glm-5.3", "google/gemini-3.1-pro-preview", 0.35, 3.3),
}
RESEARCH_MODELS = ["qwen/qwen3.8-27b", "nvidia/nvidia-nemotron-3.5-super-120b-a12b-bf16"]
CONTRACTS = [  # id, provider, gpu, start, end, gpus, rate, overage, notice days, auto renew
    ("NB-2025-01", "northbeam", "h100", date(2025, 6, 1), date(2027, 1, 31), 192, 2.10, 3.20, 60, False),
    ("NB-2026-02", "northbeam", "h100", date(2026, 9, 1), date(2027, 1, 31), 64, 2.25, 3.20, 60, False),
    ("CB-2026-01", "cobalt", "h200", date(2026, 3, 1), date(2027, 8, 31), 128, 2.85, 3.90, 90, True),
]
ON_DEMAND = {("stratus", "h100"): 3.49, ("stratus", "a100"): 1.89}
APPLIED = ["s.patel", "j.ruiz", "l.moreau"]
RESEARCH = ["a.chen", "m.okafor", "k.ito", "d.brandt"]


def reserved_gpus(provider, gpu, d):
    return sum(c[5] for c in CONTRACTS if c[1] == provider and c[2] == gpu and c[3] <= d <= c[4])


# ------------------------------------------------------------------ jobs
# Each job: dict(job_id, start, length, gpus, util, provider, gpu, tags..., truth bucket/customer)
jobs = []
load = {}  # (provider, gpu, date) -> GPUs already placed
_seq = [0]


def place(start, length, gpus, prefer):
    """Put a job on the first pool in `prefer` with room for its whole run, else Stratus on demand."""
    for prov, gpu in prefer:
        cap = min(reserved_gpus(prov, gpu, start + timedelta(days=i)) for i in range(length))
        extra = (0.10 if prov == "cobalt" else 0.04) * cap  # burst above the reservation is billed at the overage rate
        used = max(load.get((prov, gpu, start + timedelta(days=i)), 0) for i in range(length))
        if cap and used + gpus <= cap + extra:
            return prov, gpu
    return "stratus", "h100"


def add(start, length, gpus, prefer, bucket, customer, **tags):
    length = max(1, min(length, (END - start).days + 1))
    prov, gpu = place(start, length, gpus, prefer) if prefer else ("stratus", "a100")
    for i in range(length):
        k = (prov, gpu, start + timedelta(days=i))
        load[k] = load.get(k, 0) + gpus
    _seq[0] += 1
    model = ECON[customer][0] if customer in ECON else (rng.choice(RESEARCH_MODELS) if bucket.startswith("research") else "")
    jobs.append(dict(job_id=f"j{_seq[0]:06d}", start=start, length=length, gpus=gpus, provider=prov, gpu=gpu,
                     util=rng.uniform(0.88, 0.99), truth_bucket=bucket, truth_customer=customer or "", model=model, **tags))


def big_pools(d):
    return [("cobalt", "h200"), ("northbeam", "h100")] if d >= date(2026, 3, 1) else [("northbeam", "h100")]


registry = []


def reg(run_id, bucket, customer, team, planned, desc):
    registry.append(dict(run_id=run_id, bucket=bucket, customer=customer or "", team=team,
                         planned_gpu_hours=planned, description=desc))


run_no = [100]
for d in days(START, END):
    t = months_between(START, d) / 12  # 0 .. 1.08 through the window
    live = [c for c in CUSTOMERS if c[3] <= d]
    # customer post-training: each live customer starts a run every ~9 days
    for cid, name, aliases, onb, *_ in live:
        force = cid == "meridian" and d == date(2026, 11, 3)
        if force or rng.random() < 1 / 11:
            run_no[0] += 1
            rid = f"r-{run_no[0]:04d}"
            gpus = rng.choice([16, 24, 32]) * (2 if cid == "ferrous" else 1)
            length = rng.randint(5, 11)
            user = rng.choice(APPLIED)
            variant = rng.choice(["rl", "sft", "cl"])
            planned = gpus * 24 * length
            if force:
                length, planned = 14, gpus * 24 * 10  # planted: runs 40% past plan
            tagged = cid != "ferrous" or rng.random() < 0.3  # Ferrous runs mostly aren't in the registry yet
            if tagged:
                reg(rid, "customer_post_training", cid, "applied", planned, f"{name}: {variant.upper()} update")
            add(d, length, gpus, big_pools(d), "customer_post_training", cid,
                namespace=f"cust-{cid}" if cid != "ferrous" else "applied",
                job_name=f"pt-{cid}-{variant}-v{rng.randint(2, 9)}", project_tag=cid if tagged else "",
                submitted_by=user, run_id=rid if tagged else "", cluster="")
    # customer inference: continuous deployments, renewed weekly as new job IDs
    if d.weekday() == 0 or d == START:
        for cid, name, aliases, onb, r0, r1 in live:
            age = months_between(onb, d)
            gpus = int((6 + 2.5 * age) * (1.6 if cid == "beacon" else 1))
            add(d, 7, gpus, [("northbeam", "h100"), ("cobalt", "h200")], "customer_inference", cid,
                namespace="serving", job_name=f"serve-{cid}-prod", project_tag=cid,
                submitted_by="deploy-bot", run_id="", cluster="")
    # customer evals / grading before updates ship
    for cid, *_ in live:
        if rng.random() < 0.25:
            add(d, 1, rng.choice([8, 16]), big_pools(d)[::-1], "customer_evals", cid,
                namespace=f"cust-{cid}" if cid != "ferrous" else "applied",
                job_name=f"eval-{cid}-grader-{rng.randint(1, 40)}", project_tag=cid,
                submitted_by=rng.choice(APPLIED), run_id="", cluster="")
    # research training: continual learning ablations and Group Size 1 sweeps
    slow = 0.45 if d >= date(2026, 11, 1) else 1.0  # research slowed in Nov: reserved H100s sit idle
    if rng.random() < (0.24 + 0.20 * t) * slow:
        run_no[0] += 1
        rid = f"r-{run_no[0]:04d}"
        gpus, length = rng.choice([32, 48, 64]), rng.randint(4, 9)
        user = rng.choice(RESEARCH)
        if d >= date(2026, 7, 1) and rng.random() < 0.5:
            name, tag = f"gs1-sweep-{rng.randint(10, 99)}", ""     # newer project: no rule covers it
        else:
            name, tag = f"rl-ablation-{rng.choice(['kl', 'lr', 'reward', 'buffer'])}-{rng.randint(1, 30)}", "research"
        if rng.random() < 0.6:
            reg(rid, "research_training", "", "research-rl", gpus * 24 * length, f"Research: {name}")
        else:
            rid = ""
        add(d, length, gpus, big_pools(d), "research_training", None, namespace="research", job_name=name,
            project_tag=tag, submitted_by=user, run_id=rid, cluster="")
    # research evals
    if rng.random() < 0.6:
        add(d, 1, rng.choice([8, 16, 24]), big_pools(d)[::-1], "research_evals", None, namespace="evals",
            job_name=f"bench-{rng.choice(['mmlu-pro', 'swe-lite', 'legalbench', 'tau', 'internal-v3'])}-ckpt{rng.randint(100, 999)}",
            project_tag="", submitted_by=rng.choice(RESEARCH + ["eval-bot"]), run_id="", cluster="")
    # nightly regression evals keep a slice of Cobalt busy every day
    if d >= date(2026, 3, 1):
        add(d, 1, 8, [("cobalt", "h200")], "research_evals", None, namespace="evals", job_name=f"bench-nightly-{d:%m%d}",
            project_tag="", submitted_by="eval-bot", run_id="", cluster="")
    # platform: CI on on-demand A100s, staging on Northbeam
    add(d, 1, rng.choice([4, 6, 8]), None, "platform_dev", None, namespace="platform", job_name=f"ci-nightly-{d:%m%d}",
        project_tag="infra", submitted_by="ci-bot", run_id="", cluster="")
    if d.weekday() == 0 or d == START:
        add(d, 7, 8, [("northbeam", "h100")], "platform_dev", None, namespace="platform", job_name="staging-serving",
            project_tag="infra", submitted_by="deploy-bot", run_id="", cluster="")
    # ambiguous jobs for the classifier
    if rng.random() < 0.35:
        user = rng.choice(RESEARCH + APPLIED)
        add(d, rng.randint(1, 4), rng.choice([8, 16]), big_pools(d), "research_training" if user in RESEARCH else "customer_evals",
            None if user in RESEARCH else rng.choice(live)[0], namespace="sandbox",
            job_name=f"exp-{rng.randint(1000, 9999)}", project_tag="", submitted_by=user, run_id="", cluster="")
    if rng.random() < 0.5:
        user = rng.choice(RESEARCH + APPLIED)
        add(d, 1, rng.choice([1, 2]), None, "platform_dev", None, namespace="sandbox",
            job_name=f"tmp-notebook-{user.split('.')[1]}", project_tag="", submitted_by=user, run_id="", cluster="")
    if rng.random() < 0.15:
        add(d, rng.randint(1, 3), 8, big_pools(d), "unknown", None, namespace="default",
            job_name=f"run-{rng.getrandbits(24):06x}", project_tag="", submitted_by="", run_id="", cluster="")

# The researcher batch that leaves reserved capacity idle: research slowed in Nov while the Sep
# expansion was still ramping, so Northbeam utilization drops (no jobs added on purpose).

# ------------------------------------------------------------------ usage rows
usage = []
for j in jobs:
    for i in range(j["length"]):
        dd = j["start"] + timedelta(days=i)
        if dd > END:
            break
        if j["provider"] == "cobalt" and dd == date(2026, 10, 17):
            continue  # planted: failed export
        hrs = round(j["gpus"] * 24 * min(1.0, j["util"] * rng.uniform(0.97, 1.03)), 1)
        row = dict(usage_date=dd.isoformat(), provider=j["provider"].title(), gpu=j["gpu"].upper(),
                   gpu_hours=hrs, job_id=j["job_id"], cluster=f"{j['provider']}-{'east' if j['provider'] != 'cobalt' else 'tx1'}",
                   namespace=j["namespace"], job_name=j["job_name"], project=j["project_tag"],
                   user=j["submitted_by"], run_id=j["run_id"],
                   pricing="reserved" if j["provider"] != "stratus" else "on_demand", model=j["model"])
        usage.append(row)
true_hours = {}
for r in usage:
    k = (r["provider"].lower(), r["gpu"].lower(), month(date.fromisoformat(r["usage_date"])))
    true_hours[k] = true_hours.get(k, 0) + r["gpu_hours"]
dups = [dict(r) for r in usage if r["usage_date"] == "2026-11-12" and r["provider"] == "Stratus"]
usage += dups  # planted: Stratus day exported twice (metered hours too high, invoice is right)

# ------------------------------------------------------------------ invoices
inv = []
n_inv = [0]


def line(m, prov, gpu, typ, hours, rate, amount=None):
    inv.append(dict(invoice_month=m.strftime("%Y-%m"), vendor=prov.title(), gpu_type=(gpu or "").upper(),
                    invoice_number=f"{prov[:2].upper()}-{m:%Y%m}", charge_type=typ, quantity=round(hours, 1),
                    unit_price=rate if rate is not None else "",
                    amount=round(amount if amount is not None else hours * rate, 2)))


for m in sorted({month(d) for d in days(START, END)}):
    mdays = [d for d in days(m, min(END, date(m.year + (m.month == 12), m.month % 12 + 1, 1) - timedelta(days=1)))]
    for prov, gpu in [("northbeam", "h100"), ("cobalt", "h200")]:
        used = true_hours.get((prov, gpu, m), 0)
        if prov == "cobalt" and m == date(2026, 10, 1):
            # the provider metered the day our export lost
            used += sum(j["gpus"] * 24 * j["util"] for j in jobs if j["provider"] == "cobalt"
                        and j["start"] <= date(2026, 10, 17) < j["start"] + timedelta(days=j["length"]))
        for c in CONTRACTS:
            if c[1] != prov or c[2] != gpu:
                continue
            res_h = sum(c[5] * 24 for d in mdays if c[3] <= d <= c[4])
            if res_h:
                rate = c[6]
                if prov == "northbeam" and m == date(2026, 11, 1) and c[0] == "NB-2025-01":
                    rate = 2.18  # planted: billed above contract
                line(m, prov, gpu, "reserved", res_h, rate)
        res_total = sum(c[5] * 24 for c in CONTRACTS for d in mdays if c[1] == prov and c[2] == gpu and c[3] <= d <= c[4])
        over = max(0.0, used - res_total)
        if prov == "cobalt" and m == date(2026, 11, 1):
            over += 1800  # planted: an overage line for hours that were never metered
        if over > 0:
            line(m, prov, gpu, "overage", over, 3.20 if prov == "northbeam" else 3.90)
    for gpu in ("h100", "a100"):
        used = true_hours.get(("stratus", gpu, m), 0)
        if used:
            line(m, "stratus", gpu, "on_demand", used, ON_DEMAND[("stratus", gpu)])
    line(m, "northbeam", None, "storage", 0, None, 18_000 + 900 * months_between(START, m))
    if m >= date(2026, 3, 1):
        line(m, "cobalt", None, "network egress", 0, None, 4_200 + rng.uniform(-300, 300))

# ------------------------------------------------------------------ token usage, revenue, third-party cost
PRICES = {}
with open(Path(__file__).resolve().parent.parent / "reference" / "trajectory_pricing.csv") as f:
    for r in csv.DictReader(f):
        PRICES[r["slug"].lower()] = {k: float(r[k]) if r[k] else 0.0 for k in ("prefill", "cached_prefill", "cache_write", "sample", "train")}
MIX = {  # share of tokens by type for each product (synthetic)
    "train": {"train_tokens": 0.60, "sample_tokens": 0.25, "prefill_tokens": 0.10, "cached_prefill_tokens": 0.05},
    "deploy": {"prefill_tokens": 0.55, "cached_prefill_tokens": 0.25, "sample_tokens": 0.20},
    "eval": {"prefill_tokens": 0.50, "cached_prefill_tokens": 0.20, "sample_tokens": 0.30},
    "grade": {"prefill_tokens": 0.65, "cached_prefill_tokens": 0.20, "cache_write_tokens": 0.05, "sample_tokens": 0.10},
}
KEY = {"prefill_tokens": "prefill", "cached_prefill_tokens": "cached_prefill", "cache_write_tokens": "cache_write",
       "sample_tokens": "sample", "train_tokens": "train"}
PRODUCT = {"customer_post_training": "train", "customer_inference": "deploy", "customer_evals": "eval"}


def price_of(tokens, slug):
    p = PRICES[slug]
    return sum(tokens.get(k, 0) / 1e6 * p[KEY[k]] for k in KEY)


hrs = {}  # (month, customer, product) -> GPU-hours actually run (truth, before planted export errors)
for j in jobs:
    if j["truth_customer"] and j["truth_bucket"] in PRODUCT:
        for i in range(j["length"]):
            dd = j["start"] + timedelta(days=i)
            if dd <= END:
                k = (month(dd), j["truth_customer"], PRODUCT[j["truth_bucket"]])
                hrs[k] = hrs.get(k, 0) + j["gpus"] * 24 * j["util"]
tokens, api, billed = [], [], {}
for (m, cid, prod), h in sorted(hrs.items()):
    base, grader, disc, rev_per_h = ECON[cid]
    target = h * rev_per_h * rng.uniform(0.95, 1.05)
    unit = price_of({k: v * 1e6 for k, v in MIX[prod].items()}, base) / 1e6  # $ per token at this mix
    n = target / unit
    row = {k: int(n * v) for k, v in MIX[prod].items()}
    tokens.append(dict(month=m.strftime("%Y-%m"), customer=cid, model=base, product=prod, **row))
    billed[(m, cid)] = billed.get((m, cid), 0) + price_of(row, base) * (1 - disc)
    if prod == "eval":  # grading the evals with a third-party model
        g = {k: int(h * 1.4e6 * v) for k, v in MIX["grade"].items()}
        tokens.append(dict(month=m.strftime("%Y-%m"), customer=cid, model=grader, product="grade", **g))
        list_usd = price_of(g, grader)
        billed[(m, cid)] += list_usd * (1 - disc)
        api.append(dict(month=m.strftime("%Y-%m"), model=grader, vendor=grader.split("/")[0], customer=cid,
                        amount_usd=round(list_usd * (1.06 if grader == "openai/gpt-6-astra" else rng.uniform(0.74, 0.80)), 2)))
        cpu = h * 6
        tokens.append(dict(month=m.strftime("%Y-%m"), customer=cid, model="", product="sandbox", cpu_hours=round(cpu, 1),
                           gib_hours=round(cpu * 4, 1)))
        billed[(m, cid)] += (cpu * 0.20 + cpu * 4 * 0.04) * (1 - disc)
for cid, *_ in CUSTOMERS:
    for m in sorted({month(d) for d in days(START, END)}):
        if (m, cid) in billed:
            gb = 8 + 9 * months_between(START, m)
            tokens.append(dict(month=m.strftime("%Y-%m"), customer=cid, model="", product="storage", storage_gb=gb))
            billed[(m, cid)] += max(0, gb - 10) * 0.15 * (1 - ECON[cid][2])
revenue = []
for (m, cid), v in sorted(billed.items()):
    f = rng.uniform(0.996, 1.004)
    if cid == "quantfin" and m == date(2026, 11, 1):
        f = 0.91  # planted: usage that was never invoiced
    revenue.append(dict(month=m.strftime("%Y-%m"), customer=cid, revenue_usd=round(v * f, 2)))

# Budget: roughly what each bucket was expected to cost, set before the month started.
RATE_GUESS = {("northbeam", "h100"): 2.15, ("cobalt", "h200"): 2.85, ("stratus", "h100"): 3.49, ("stratus", "a100"): 1.89}
est = {}
for j in jobs:
    for i in range(j["length"]):
        dd = j["start"] + timedelta(days=i)
        if dd > END or j["truth_bucket"] == "unknown":
            continue
        k = (month(dd), j["truth_bucket"])
        est[k] = est.get(k, 0) + j["gpus"] * 24 * j["util"] * RATE_GUESS[(j["provider"], j["gpu"])]
budget = []
for (m, b), v in sorted(est.items()):
    factor = rng.uniform(0.97, 1.08)
    if b == "research_training" and m == date(2026, 11, 1):
        factor = 0.84  # planted: research plan was cut for Nov but a late sweep wasn't
    budget.append(dict(month=m.strftime("%Y-%m"), bucket=b, budget_usd=round(v * factor, -3)))
for m in sorted({month(d) for d in days(START, END)}):
    res_cost = sum(c[5] * 24 * c[6] * len([d for d in days(m, month_last(m)) if c[3] <= d <= c[4]]) for c in CONTRACTS)
    budget.append(dict(month=m.strftime("%Y-%m"), bucket="idle_reserved", budget_usd=round(0.12 * res_cost, -3)))
for k in (1, 2, 3):  # forward budget for the Forecast tab
    m = date(2026 + (11 + k - 1) // 12, (11 + k - 1) % 12 + 1, 1)
    for b in ["customer_post_training", "customer_inference", "customer_evals", "research_training", "research_evals",
              "platform_dev", "idle_reserved"]:
        last = next(x["budget_usd"] for x in budget if x["month"] == "2026-11" and x["bucket"] == b)
        budget.append(dict(month=m.strftime("%Y-%m"), bucket=b, budget_usd=round(last * (1.04 ** k), -3)))

# ------------------------------------------------------------------ write
OUT.mkdir(parents=True, exist_ok=True)


def write(name, rows, cols=None):
    cols = cols or list(rows[0].keys())
    with open(OUT / name, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        w.writerows(rows)


rng.shuffle(usage)
write("gpu_usage.csv", usage)
write("provider_invoices.csv", inv)
write("vendor_contracts.csv", [dict(contract_id=c[0], provider=c[1].title(), gpu_type=c[2].upper(), start_date=c[3],
                                    end_date=c[4], committed_gpus=c[5], rate_per_gpu_hour=c[6], overage_rate=c[7],
                                    notice_days=c[8], auto_renew=c[9]) for c in CONTRACTS])
write("run_registry.csv", registry)
write("customers.csv", [dict(customer=c[0], display_name=c[1], aliases=c[2], discount_pct=ECON[c[0]][2]) for c in CUSTOMERS])
write("token_usage.csv", tokens, ["month", "customer", "model", "product", "prefill_tokens", "cached_prefill_tokens",
                                  "cache_write_tokens", "sample_tokens", "train_tokens", "cpu_hours", "gib_hours", "storage_gb"])
write("third_party_api_spend.csv", api)
write("customer_revenue.csv", revenue)
write("compute_budget.csv", budget)
write("_truth_jobs.csv", [dict(job_id=j["job_id"], bucket=j["truth_bucket"], customer=j["truth_customer"]) for j in jobs])
print(f"Wrote synthetic data to {OUT}: {len(usage):,} usage rows, {len(jobs):,} jobs, {len(inv)} invoice lines, "
      f"{len(registry)} registry runs.")
