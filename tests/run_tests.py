#!/usr/bin/env python3
"""
End-to-end tests. Run from the repo root:  python tests/run_tests.py

  1. example close: every planted problem is caught by the right check
  2. classifier: everything it accepts matches the synthetic ground truth
  3. live API path: Jev and LLM calls against a local mock server (payload, parsing, threshold, fallback)
  4. workbook parity (needs LibreOffice): Excel formulas reproduce the SQL numbers, no error cells
  5. paste test (needs LibreOffice): a blank template filled by hand with someone's own data works,
     and the Start tab flags a customer missing from the list
"""

import json
import shutil
import subprocess
import sys
import threading
from datetime import date
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import duckdb
import pandas as pd
import yaml
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from lib import classify, sources  # noqa: E402
from lib.run import close  # noqa: E402

OK = []


def check(cond, msg):
    print(("  PASS " if cond else "  FAIL ") + msg)
    OK.append(bool(cond))


def recalc(path, outdir):
    office = shutil.which("soffice") or shutil.which("libreoffice")
    if not office:
        return None
    outdir.mkdir(parents=True, exist_ok=True)
    subprocess.run([office, "--headless", "--calc", "--convert-to", "xlsx", "--outdir", str(outdir), str(path)],
                   capture_output=True, timeout=300)
    out = outdir / Path(path).name
    return load_workbook(out, data_only=True) if out.exists() else None


def error_cells(wb):
    bad = []
    for ws in wb.worksheets:
        if ws.title.startswith("Data_"):
            continue
        for row in ws.iter_rows():
            for c in row:
                if isinstance(c.value, str) and (c.value.startswith(("#DIV", "#VALUE", "#REF", "#NAME", "#N/A", "#NUM")) or c.value.startswith("Err:")):
                    bad.append(f"{ws.title}!{c.coordinate}={c.value}")
    return bad


# ------------------------------------------------------------------ 1. example close
print("1. Example close")
subprocess.run([sys.executable, str(ROOT / "examples/generate_example_data.py")], check=True, capture_output=True)
cfg = yaml.safe_load((ROOT / "examples/config.example-data.yaml").read_text())
out = ROOT / "tests/outputs/example"
shutil.rmtree(out, ignore_errors=True)
xlsx, summ = close(cfg, ROOT, out_dir=out, verbose=False)
ck = pd.DataFrame(summ["checks"])
flag = lambda n, s=None: ((ck.check_no == n) & (ck.status == "FLAG") & (ck.scope.str.contains(s) if s else True)).any()  # noqa: E731
check(flag(1, "reporting"), "duplicate Stratus rows flagged")
check(flag(2, "cobalt"), "missing Cobalt export day flagged")
check(flag(4, "cobalt h200 2026-11"), "Cobalt overbilled overage hours flagged")
check(flag(6, "northbeam h100 2026-11 reserved"), "Northbeam rate above contract flagged")
check(flag(11, "research_training"), "research training over budget flagged")
check(flag(12, "meridian"), "Meridian run over plan flagged")
check(((ck.check_no == 13) & (ck.status == "INFO")).sum() == 2, "Northbeam notice deadlines surfaced")
check(not ((ck.check_no == 6) & (ck.status == "FLAG") & ~ck.scope.str.contains("northbeam h100 2026-11")).any(), "no false rate flags")
check(abs(summ["expected_gpu_cost_usd"] - sum(summ["by_bucket"].values())) < 0.05, "bucket costs sum to expected cost")
check(flag(14, "quantfin"), "Quantfin uninvoiced usage flagged (billed vs booked)")
check(((ck.check_no == 14) & (ck.status == "FLAG")).sum() == 1, "no other billed-vs-booked flags")
check(flag(16, "gpt-6-astra / meridian"), "GPT-6 Astra resold below vendor cost flagged")
check(flag(16, "gemini"), "Ferrous discount on resold Gemini tokens flagged")
check(((ck.check_no == 15) & (ck.status == "PASS")).any(), "every model used is on the price list")

# ------------------------------------------------------------------ 2. classifier accuracy
print("2. Classifier vs ground truth")
con = duckdb.connect()
sources.load_all(con, cfg, ROOT)
cls = classify.classify(con, cfg, verbose=False)
u = con.execute("""SELECT job_id, any_value(namespace) namespace, any_value(job_name) job_name, any_value(project_tag) project_tag,
                   any_value(submitted_by) submitted_by, any_value(run_id) run_id, any_value(cluster) cluster, SUM(gpu_hours) h
                   FROM src_compute_usage GROUP BY 1""").df()
u["tag_key"] = [classify.tag_key(r) for r in u.to_dict("records")]
t = pd.read_csv(ROOT / "examples/data/_truth_jobs.csv", dtype=str, keep_default_na=False)
m = u.merge(cls[["tag_key", "bucket", "customer", "method"]], on="tag_key").merge(t, on="job_id", suffixes=("", "_true"))
placed = m[m.method != "unallocated"]
acc = ((placed.bucket == placed.bucket_true) & (placed.customer.fillna("") == placed.customer_true)).mul(placed.h).sum() / placed.h.sum()
check(acc > 0.99, f"accepted classifications match truth ({acc:.1%} of GPU-hours)")
check(m[m.method == "unallocated"].h.sum() / m.h.sum() < 0.05, "unallocated under 5% of GPU-hours")
check({"jev", "llm", "unallocated"} <= set(cls.method), "Jev, LLM fallback and unallocated all exercised")

# ------------------------------------------------------------------ 3. live API path against a mock server
print("3. Live API path (mock Jev + LLM server)")
calls = {"jev": 0, "llm": 0}


class Mock(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.path.startswith("/jev"):
            calls["jev"] += 1
            assert set(body) >= {"model", "state", "questions"} and body["questions"]["bucket"]["type"] == "choice"
            name = body["state"]["job"]["job_name"]
            sure = name.startswith(("gs1", "serve-ferrous", "pt-ferrous", "eval-ferrous", "tmp-notebook"))
            cust = "ferrous" if "ferrous" in name else "none"
            b = ("customer_inference" if "serve" in name else "customer_post_training" if name.startswith("pt-") else
                 "customer_evals" if name.startswith("eval-") else "platform_dev" if "notebook" in name else "research_training")
            out = {"answers": {"bucket": {"type": "choice", "choice": b, "probability": 0.93 if sure else 0.41},
                               "customer": {"type": "choice", "choice": cust, "probability": 0.95}},
                   "usage": {"input_tokens": 900}}
        else:
            calls["llm"] += 1
            assert body["model"] and body["messages"]
            out = {"content": [{"type": "text", "text": json.dumps({"bucket": "research_training", "customer": "none",
                                                                     "confidence": 0.7, "reason": "mock"})}],
                   "usage": {"input_tokens": 1200, "output_tokens": 60}}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(data)


srv = HTTPServer(("127.0.0.1", 0), Mock)
threading.Thread(target=srv.serve_forever, daemon=True).start()
port = srv.server_address[1]
live = yaml.safe_load(yaml.safe_dump(cfg))
live["classifier"]["jev"].update(mode="live", url=f"http://127.0.0.1:{port}/jev", api_key_env="MOCK_KEY")
live["classifier"]["llm"].update(mode="live", url=f"http://127.0.0.1:{port}/llm", api_key_env="MOCK_KEY")
import os  # noqa: E402
os.environ["MOCK_KEY"] = "test"
con2 = duckdb.connect()
sources.load_all(con2, live, ROOT)
cl2 = classify.classify(con2, live, verbose=False)
srv.shutdown()
check(calls["jev"] > 0 and calls["llm"] > 0, f"Jev called {calls['jev']}x, LLM only for the rest ({calls['llm']}x)")
check(calls["llm"] < calls["jev"], "LLM called fewer times than Jev")
check((cl2.method == "jev").sum() > 0 and (cl2[cl2.method == "jev"].confidence >= 0.8).all(), "Jev answers accepted only at/above threshold")
check(cl2.model_cost_usd.sum() > 0, f"model cost tracked (${cl2.model_cost_usd.sum():.4f})")
check(not cl2.reason.str.contains("simulated").any(), "live mode never labelled simulated")

# ------------------------------------------------------------------ 4. workbook parity
print("4. Workbook formulas (LibreOffice recalculation)")
wb = recalc(xlsx, ROOT / "tests/outputs/recalc")
if wb is None:
    print("  SKIP LibreOffice not installed (Excel recalculates on open)")
else:
    bad = error_cells(wb)
    check(not bad, f"no error cells on report tabs {bad[:5]}")
    s = wb["Summary"]
    check(abs(s["B6"].value - summ["expected_gpu_cost_usd"]) < 1, "Summary expected cost = SQL")
    check(abs(s["B7"].value - summ["invoiced_gpu_usd"]) < 1, "Summary invoiced = SQL")
    rev = pd.read_csv(ROOT / "examples/data/customer_revenue.csv")
    alloc = pd.read_csv(out / "data_2026-11/Data_Alloc.csv", parse_dates=["month"])
    c = wb["Customers"]
    row = next(r for r in range(9, 40) if c.cell(r, 1).value == "ferrous")
    r_py = rev[(rev.month == "2026-11") & (rev.customer == "ferrous")].revenue_usd.sum()
    c_py = alloc[(alloc.month == "2026-11-01") & (alloc.customer == "ferrous")].cost_usd.sum()
    api = pd.read_csv(out / "data_2026-11/Data_ApiCost.csv", parse_dates=["month"])
    a_py = api[(api.month == "2026-11-01") & (api.customer == "ferrous")].cost_usd.sum()
    check(abs(c.cell(row, 12).value - (r_py - c_py - a_py)) < 1, f"Customers gross margin = Python (ferrous {r_py - c_py - a_py:,.0f})")
    bill = pd.read_csv(out / "data_2026-11/Data_Billing.csv", parse_dates=["month"])
    b_py = bill[(bill.month == "2026-11-01") & (bill.customer == "ferrous")].billed_usd.sum()
    check(abs(c.cell(row, 4).value - b_py) < 1, "Customers usage-billed revenue = Python")
    m = wb["Models"]
    check(abs(m["E21"].value - bill[bill.month == "2026-11-01"].query("model == model and model != ''").billed_usd.sum()) < 1,
          "Models tab billed total = Python (token products)")
    price = pd.read_csv(ROOT / "reference/trajectory_pricing.csv")
    q = price[price.slug == "Qwen/Qwen3.5-397B-A17B"].iloc[0]
    row = bill[(bill.month == "2026-11-01") & (bill.customer == "lexora") & (bill["product"] == "train")].iloc[0]
    hand = (row.prefill_tokens * q.prefill + row.cached_prefill_tokens * q.cached_prefill + row.sample_tokens * q["sample"]
            + row.train_tokens * q.train) / 1e6 * (1 - 0.10)
    check(abs(hand - row.billed_usd) < 0.01, f"one billing line re-priced by hand from the public price list (${hand:,.2f})")
    st = wb["Start"]
    check(all(st.cell(r, 9).value == "OK" for r in range(6, 15)), "Start data-health panel all OK")

# ------------------------------------------------------------------ 5. paste test on the blank template
print("5. Paste your own data into the blank template")
tpl = load_workbook(ROOT / "template/Compute_Close_Template.xlsx")
tpl["Data_Params"]["B2"] = date(2027, 3, 1)
tpl["Data_Params"]["B3"] = date(2026, 4, 1)
tpl["Data_Params"]["B4"] = "Pasted Co"
rows = [  # month, provider, gpu, bucket, customer, team, method, hours, cost
    (date(2027, 3, 1), "acme-cloud", "h100", "customer_post_training", "alpha", "applied", "rule", 1000, 2500),
    (date(2027, 3, 1), "acme-cloud", "h100", "customer_inference", "beta", "applied", "rule", 400, 1000),
    (date(2027, 3, 1), "acme-cloud", "h100", "research_training", "", "research", "rule", 2000, 5000),
    (date(2027, 3, 1), "acme-cloud", "h100", "idle_reserved", "", "unassigned", "derived", 200, 500),
    (date(2027, 2, 1), "acme-cloud", "h100", "customer_post_training", "alpha", "applied", "rule", 800, 2000),
]
for i, rr in enumerate(rows, start=2):
    for j, v in enumerate(rr, start=1):
        tpl["Data_Alloc"].cell(i, j, v)
for i, rr in enumerate([(date(2027, 3, 1), "alpha", 9000), (date(2027, 3, 1), "beta", 800), (date(2027, 3, 1), "gamma", 500)], start=2):
    for j, v in enumerate(rr, start=1):
        tpl["Data_Revenue"].cell(i, j, v)
for i, rr in enumerate([("alpha", "Alpha Inc"), ("beta", "Beta LLC")], start=2):   # gamma deliberately missing
    for j, v in enumerate(rr, start=1):
        tpl["Data_Customers"].cell(i, j, v)
pasted = ROOT / "tests/outputs/Pasted.xlsx"
tpl.save(pasted)
wb = recalc(pasted, ROOT / "tests/outputs/recalc_paste")
if wb is None:
    print("  SKIP LibreOffice not installed")
else:
    bad = error_cells(wb)
    check(not bad, f"no error cells with only Alloc / Revenue / Customers pasted {bad[:5]}")
    c = wb["Customers"]
    check(c["A9"].value == "alpha" and abs(c["L9"].value - (9000 - 2500)) < 0.01, "alpha margin = 9,000 - 2,500")
    check(abs(c["L10"].value - (800 - 1000)) < 0.01 and c["M10"].value < 0, "beta shows a negative margin")
    check(abs(c["N9"].value - 2500 / 8500 * 500) < 0.01, "overhead loaded by usage share (2,500 / 8,500 of the 500 idle)")
    check(c["D9"].value in (None, ""), "usage-billed column stays blank when no billing data is pasted")
    check(wb["Start"]["I11"].value.startswith("Fix"), "Start flags revenue customer missing from Data_Customers")
    check(abs(wb["Summary"]["B6"].value - 9000) < 0.01, "Summary total = pasted rows for the as-of month")

print(f"\n{sum(OK)}/{len(OK)} passed")
sys.exit(0 if all(OK) else 1)
