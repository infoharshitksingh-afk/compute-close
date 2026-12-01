"""
The monthly compute close: sources -> DuckDB -> classifier -> SQL -> Data_ tables -> workbook.

    python computeclose.py run [--as-of 2026-11] [--config config.yaml]
"""

import calendar
import json
from datetime import date, datetime
from pathlib import Path

import duckdb
import pandas as pd
from openpyxl import load_workbook

from . import classify, sources
from . import contract as C
from .schema import DATA_SHEETS, PARAMS, PARAM_ROW, WINDOW

ROOT = Path(__file__).resolve().parent.parent
SQL = ROOT / "sql"
TEMPLATE = ROOT / "template" / "Compute_Close_Template.xlsx"
SQL_FILES = ["10_usage.sql", "20_capacity.sql", "30_allocation.sql", "40_analytics.sql", "45_billing.sql", "50_checks.sql"]


def month_first(s):
    y, m = map(int, str(s)[:7].split("-"))
    return date(y, m, 1)


def month_end(d):
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])


def add_months(d, n):
    y, m = divmod(d.month - 1 + n, 12)
    return date(d.year + y, m + 1, 1)


def params_sql(con, cfg, as_of):
    ck = cfg.get("checks") or {}
    g = lambda k, d: float(ck.get(k, d))  # noqa: E731
    con.execute(f"""
        CREATE OR REPLACE TABLE p AS SELECT
            DATE '{as_of}' AS as_of_month, DATE '{month_end(as_of)}' AS as_of_end,
            DATE '{add_months(as_of, -(WINDOW - 1))}' AS window_start,
            {g('hours_tolerance_pct', 0.01)} AS tol_hours, {g('amount_tolerance_pct', 0.005)} AS tol_amount,
            {g('rate_tolerance', 0.005)} AS tol_rate, {g('unallocated_threshold', 0.05)} AS unalloc_thr,
            {g('idle_threshold', 0.15)} AS idle_thr, {g('budget_tolerance_pct', 0.10)} AS budget_tol,
            {g('run_overrun_pct', 0.20)} AS run_over, {int(ck.get('renewal_window_days', 60))} AS renewal_days,
            {g('revenue_tolerance_pct', 0.02)} AS rev_tol
    """)
    pr = cfg.get("pricing") or {}
    con.execute(f"""CREATE OR REPLACE TABLE pricing_params AS SELECT
        {float(pr.get('sandbox_cpu_hour', 0.20))} AS cpu_hour, {float(pr.get('sandbox_gib_hour', 0.04))} AS gib_hour,
        {float(pr.get('trace_storage_free_gb', 10))} AS storage_free_gb, {float(pr.get('trace_storage_gb_month', 0.15))} AS storage_gb_month""")
    con.execute("CREATE OR REPLACE TABLE rate_card (provider VARCHAR, gpu_type VARCHAR, rate_per_gpu_hour DOUBLE)")
    for r in cfg.get("rate_card") or []:
        con.execute("INSERT INTO rate_card VALUES (?, ?, ?)",
                    [str(r["provider"]).strip().lower(), str(r["gpu_type"]).strip().lower(), float(r["rate_per_gpu_hour"])])


def detect_as_of(con):
    mx = con.execute("SELECT MAX(date) FROM src_compute_usage").fetchone()[0]
    if mx is None:
        raise ValueError("compute_usage has no rows with a valid date.")
    return month_first(mx) if mx == month_end(mx) else add_months(month_first(mx), -1)


def export(con, cfg, status, as_of, class_df):
    q = lambda s: con.execute(s).df()  # noqa: E731
    d = {}
    first, last = con.execute("SELECT MIN(date), MAX(date) FROM usage_rows").fetchone()
    cl = cfg.get("classifier") or {}
    vals = {
        "as_of_month": as_of, "window_start": add_months(as_of, -(WINDOW - 1)),
        "company_name": cfg.get("company_name", "Company"), "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "sources_loaded": ", ".join(k for k, v in status.items() if v == "loaded"),
        "data_first_date": first, "data_last_date": last,
        "classifier_threshold": float(cl.get("threshold", 0.8)),
        "jev_mode": (cl.get("jev") or {}).get("mode", "simulated"), "llm_mode": (cl.get("llm") or {}).get("mode", "simulated"),
        "classifier_cost_usd": float(class_df["model_cost_usd"].sum()),
        "data_note": cfg.get("data_note", ""),
    }
    d["Data_Params"] = pd.DataFrame([{"key": k, "value": vals[k], "description": desc} for k, desc in PARAMS])
    prov = [r[0] for r in con.execute("SELECT provider FROM pool_out GROUP BY 1 ORDER BY SUM(expected_cost) DESC").fetchall()]
    pools = con.execute("SELECT provider, gpu_type FROM pool_out GROUP BY 1, 2 ORDER BY SUM(expected_cost) DESC").fetchall()
    teams = [r[0] for r in con.execute("SELECT team FROM alloc_window WHERE team <> 'unassigned' GROUP BY 1 ORDER BY SUM(cost_usd) DESC").fetchall()]
    models = [r[0] for r in con.execute("SELECT model FROM model_list").fetchall()]
    n = max(len(prov), len(pools), len(teams), len(models), 1)
    d["Data_Lists"] = pd.DataFrame({"n": range(1, n + 1),
                                    "provider": prov + [None] * (n - len(prov)),
                                    "pool_provider": [p for p, _ in pools] + [None] * (n - len(pools)),
                                    "pool_gpu_type": [g for _, g in pools] + [None] * (n - len(pools)),
                                    "team": teams + [None] * (n - len(teams)),
                                    "model": models + [None] * (n - len(models))})
    idle_t = (cfg.get("accounting") or {}).get("idle_treatment", "R&D")
    d["Data_Buckets"] = pd.DataFrame([{"bucket": b, "label": v[0], "treatment": idle_t if b == "idle_reserved" else v[1],
                                       "description": v[2]} for b, v in C.BUCKETS.items()])
    d["Data_Alloc"] = q("""SELECT month, provider, gpu_type, bucket, customer, team, method, gpu_hours, cost_usd, model
                           FROM alloc_window ORDER BY month, provider, gpu_type, bucket, customer, team, model""")
    d["Data_Billing"] = q(f"SELECT {', '.join(DATA_SHEETS['Data_Billing'])} FROM billing_out")
    d["Data_ApiCost"] = q("SELECT month, customer, model, cost_usd FROM api_cost_out")
    d["Data_Prices"] = q("SELECT slug, model_name, kind, prefill, cached_prefill, cache_write, sample, train FROM prices ORDER BY kind DESC, sample DESC")
    d["Data_Pools"] = q(f"SELECT {', '.join(DATA_SHEETS['Data_Pools'])} FROM pool_out ORDER BY month, provider, gpu_type")
    d["Data_OtherCharges"] = q("SELECT month, provider, line_types, amount_usd FROM inv_other, p WHERE month BETWEEN p.window_start AND p.as_of_month ORDER BY 1, 2")
    d["Data_Contracts"] = q(f"SELECT {', '.join(DATA_SHEETS['Data_Contracts'])} FROM src_vendor_contracts ORDER BY end_date, provider")
    d["Data_Runs"] = q(f"SELECT {', '.join(DATA_SHEETS['Data_Runs'])} FROM runs_out")
    d["Data_Class"] = q(f"SELECT {', '.join(DATA_SHEETS['Data_Class'])} FROM class_out")
    d["Data_ClassMethod"] = q("SELECT method, tag_sets, gpu_hours, cost_usd FROM class_method ORDER BY cost_usd DESC")
    d["Data_Customers"] = q("SELECT customer, display_name FROM customer_list")
    d["Data_Revenue"] = q("SELECT month, customer, revenue_usd FROM src_customer_revenue, p WHERE month BETWEEN p.window_start AND p.as_of_month ORDER BY 1, 2")
    d["Data_Budget"] = q("SELECT month, bucket, budget_usd FROM src_budget, p WHERE month BETWEEN p.window_start AND p.as_of_month + INTERVAL 3 MONTH ORDER BY 1, 2")
    d["Data_Checks"] = q("""SELECT check_no, check_name, scope, expected, actual, usd_impact, status, detail FROM checks
                            ORDER BY CASE status WHEN 'FLAG' THEN 0 WHEN 'INFO' THEN 1 WHEN 'SKIP' THEN 2 ELSE 3 END,
                                     check_no, ABS(usd_impact) DESC, scope""")
    for name, cols in DATA_SHEETS.items():
        d[name] = d[name][cols] if len(d[name]) else pd.DataFrame(columns=cols)
    return d


def _cell_value(v):
    if v is None:
        return None
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    if isinstance(v, pd.Timestamp):
        return v.to_pydatetime() if (v.hour or v.minute) else v.date()
    if hasattr(v, "item"):
        return v.item()
    return v


def fill_workbook(data, cfg, out_path, input_cells):
    wb = load_workbook(TEMPLATE)
    for name, cols in DATA_SHEETS.items():
        ws = wb[name]
        if name == "Data_Params":
            df = data[name]
            for k, _ in PARAMS:
                c = ws.cell(row=PARAM_ROW[k], column=2, value=_cell_value(df.loc[df["key"] == k, "value"].iloc[0]))
                if isinstance(c.value, (date, datetime)):
                    c.number_format = "yyyy-mm-dd"
            continue
        if ws.max_row > 1:
            ws.delete_rows(2, ws.max_row)
        for i, row in enumerate(data[name].itertuples(index=False), start=2):
            for j, v in enumerate(row, start=1):
                c = ws.cell(row=i, column=j, value=_cell_value(v))
                if isinstance(c.value, (date, datetime)):
                    c.number_format = "yyyy-mm-dd"
    for key, (sheet, ref) in input_cells.items():   # e.g. forecast.growth.base -> cfg['forecast']['growth']['base']
        v = cfg
        for part in key.split("."):
            v = v.get(part) if isinstance(v, dict) else None
        if isinstance(v, (int, float)) and not isinstance(v, bool):
            wb[sheet][ref].value = v
    wb.calculation.fullCalcOnLoad = True  # Excel recalculates every formula when the file opens
    wb.save(out_path)


def close(cfg, base_dir, as_of=None, out_dir=None, verbose=True):
    say = print if verbose else (lambda *a, **k: None)
    out_dir = Path(out_dir or (cfg.get("outputs") or {}).get("dir", "outputs"))
    if not out_dir.is_absolute():
        out_dir = Path(base_dir) / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    con = duckdb.connect()
    status = sources.load_all(con, cfg, base_dir)
    say(f"Sources: {', '.join(f'{k}={v}' for k, v in status.items())}")
    as_of = month_first(as_of) if as_of else detect_as_of(con)
    params_sql(con, cfg, as_of)
    class_df = classify.classify(con, cfg, cache_path=out_dir / "classification_cache.csv", verbose=verbose)
    for f in SQL_FILES:
        con.execute((SQL / f).read_text())
    data = export(con, cfg, status, as_of, class_df)

    if not TEMPLATE.exists() or not TEMPLATE.with_name("input_cells.json").exists():
        from .workbook import build
        build(TEMPLATE)
    input_cells = json.loads(TEMPLATE.with_name("input_cells.json").read_text())
    xlsx = out_dir / f"Compute_Close_{as_of:%Y-%m}.xlsx"
    fill_workbook(data, cfg, xlsx, input_cells)

    csv_dir = out_dir / f"data_{as_of:%Y-%m}"
    csv_dir.mkdir(exist_ok=True)
    for name, df in data.items():
        df.to_csv(csv_dir / f"{name}.csv", index=False)
    class_df.drop(columns=["tag_key"]).to_csv(out_dir / f"classification_{as_of:%Y-%m}.csv", index=False)
    checks = data["Data_Checks"]
    tot = con.execute("SELECT SUM(cost_usd) FROM alloc, p WHERE month = p.as_of_month").fetchone()[0] or 0
    inv = con.execute("SELECT SUM(invoiced_usd) FROM pool_out, p WHERE month = p.as_of_month").fetchone()[0] or 0
    summary = {"as_of": str(as_of), "sources": status, "workbook": str(xlsx),
               "expected_gpu_cost_usd": round(tot, 2), "invoiced_gpu_usd": round(inv, 2),
               "by_bucket": {b: round(v, 2) for b, v in con.execute(
                   "SELECT bucket, SUM(cost_usd) FROM alloc, p WHERE month = p.as_of_month GROUP BY 1 ORDER BY 2 DESC").fetchall()},
               "classification": class_df["method"].value_counts().to_dict(),
               "checks": json.loads(checks.to_json(orient="records", date_format="iso"))}
    (out_dir / f"close_{as_of:%Y-%m}.json").write_text(json.dumps(summary, indent=1, default=str))
    con.close()
    n_flag = int((checks["status"] == "FLAG").sum()) if len(checks) else 0
    say(f"Close {as_of:%b %Y}: expected GPU cost ${tot:,.0f}, invoiced ${inv:,.0f}, {n_flag} checks flagged. Workbook: {xlsx}")
    return xlsx, summary
