"""
Layout of the Data_ sheets: the ONLY place numbers enter the workbook. The runner writes SQL results
here; every report tab is a formula that reads these sheets. A team without Python can paste its own
query results (or exports) into the same columns and the workbook still works: report tabs use
SUMIFS over whole columns, so any number of rows is fine.

Rules for pasting by hand:
  * month columns hold a real date on the 1st of the month (2026-11-01), not text
  * bucket values must be one of the keys on Data_Buckets
  * provider / gpu_type / customer / team are matched as text (case-insensitive in Excel)
"""

WINDOW = 12          # months shown, ending at the as-of month
MAX_PROVIDERS = 8
MAX_POOLS = 12
MAX_TEAMS = 10
MAX_CUSTOMERS = 25
MAX_CONTRACTS = 20
MAX_RUNS = 40
MAX_CLASS = 80
MAX_CHECKS = 150
MAX_MODELS = 15

DATA_SHEETS = {
    "Data_Params": ["key", "value", "description"],
    "Data_Lists": ["n", "provider", "pool_provider", "pool_gpu_type", "team", "model"],
    "Data_Buckets": ["bucket", "label", "treatment", "description"],
    "Data_Alloc": ["month", "provider", "gpu_type", "bucket", "customer", "team", "method", "gpu_hours", "cost_usd", "model"],
    "Data_Pools": ["month", "provider", "gpu_type", "reserved_hours", "used_hours", "over_hours", "idle_hours",
                   "reserved_cost", "over_cost", "idle_cost", "expected_cost", "billable_hours", "invoiced_hours",
                   "invoiced_usd"],
    "Data_OtherCharges": ["month", "provider", "line_types", "amount_usd"],
    "Data_Contracts": ["contract_id", "provider", "gpu_type", "start_date", "end_date", "committed_gpus",
                       "rate_per_gpu_hour", "overage_rate", "notice_days", "auto_renew"],
    "Data_Runs": ["run_id", "bucket", "customer", "team", "planned_gpu_hours", "actual_gpu_hours", "cost_usd",
                  "cost_asof", "first_date", "last_date", "description"],
    "Data_Class": ["job_name", "namespace", "project_tag", "submitted_by", "run_id", "bucket", "customer", "team",
                   "method", "confidence", "jev_bucket", "jev_probability", "llm_bucket", "llm_confidence",
                   "needs_review", "gpu_hours_asof", "cost_asof", "reason"],
    "Data_ClassMethod": ["method", "tag_sets", "gpu_hours", "cost_usd"],
    "Data_Customers": ["customer", "display_name"],
    "Data_Revenue": ["month", "customer", "revenue_usd"],
    "Data_Budget": ["month", "bucket", "budget_usd"],
    "Data_Billing": ["month", "customer", "model", "product", "prefill_tokens", "cached_prefill_tokens", "cache_write_tokens",
                     "sample_tokens", "train_tokens", "cpu_hours", "gib_hours", "storage_gb", "list_usd", "discount_pct",
                     "billed_usd"],
    "Data_ApiCost": ["month", "customer", "model", "cost_usd"],
    "Data_Prices": ["slug", "model_name", "kind", "prefill", "cached_prefill", "cache_write", "sample", "train"],
    "Data_Checks": ["check_no", "check_name", "scope", "expected", "actual", "usd_impact", "status", "detail"],
}

# Data_Params is a fixed list: formulas read value cells by position (row = index + 2).
PARAMS = [
    ("as_of_month", "Month this close covers (first day of month)"),
    ("window_start", "First month of the 12-month reporting window"),
    ("company_name", "Shown in titles"),
    ("generated_at", "When the runner produced this workbook"),
    ("sources_loaded", "Sources connected for this close"),
    ("data_first_date", "First date with usage"),
    ("data_last_date", "Last date with usage"),
    ("classifier_threshold", "Jev answers at or above this probability are accepted"),
    ("jev_mode", "live = real Jev API; simulated = example stand-in; off"),
    ("llm_mode", "live = real LLM API; simulated = example stand-in; off"),
    ("classifier_cost_usd", "What Jev + the LLM cost to classify this close"),
    ("data_note", "Shown on every tab"),
]
PARAM_ROW = {k: i + 2 for i, (k, _) in enumerate(PARAMS)}


def P(key):
    """Absolute reference to a parameter's value cell."""
    return f"Data_Params!$B${PARAM_ROW[key]}"
