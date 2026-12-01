"""
The data contract: every source the close can use, the standard field names the SQL expects,
and the column names we try automatically when mapping a team's own data.

A source is REQUIRED or OPTIONAL. Optional sources switch features on: no contracts table means
no commitment or rate checks, no revenue table means the Customers tab shows cost only, and so on.
"""

SOURCES = {
    "compute_usage": {
        "required": True,
        "what": "GPU usage from the scheduler or the providers' usage exports: one row per job per day "
                "(or per job). The raw tags (namespace, job name, project, who submitted it) are what the "
                "classifier reads to put each job in a bucket.",
        "fields": {"required": ["date", "provider", "gpu_type", "gpu_hours", "job_id"],
                   "optional": ["cluster", "namespace", "job_name", "project_tag", "submitted_by", "team",
                                "run_id", "pricing_type", "model"]},
    },
    "provider_invoices": {
        "required": True,
        "what": "Invoice lines from each GPU / cloud provider. One row per line (or per provider per GPU type "
                "per month). Lines with no GPU type (storage, network, support) are reported separately.",
        "fields": {"required": ["month", "provider", "hours_billed", "amount_usd"],
                   "optional": ["gpu_type", "invoice_id", "line_type", "rate_per_gpu_hour", "credits_usd"]},
    },
    "vendor_contracts": {
        "required": False,
        "what": "Signed compute contracts: reserved GPUs, rates and terms. Enables commitment, idle-capacity, "
                "rate and renewal checks. Without it every GPU-hour is priced from the rate card in config.",
        "fields": {"required": ["provider", "gpu_type", "start_date", "end_date", "committed_gpus", "rate_per_gpu_hour"],
                   "optional": ["contract_id", "overage_rate", "notice_days", "auto_renew"]},
    },
    "run_registry": {
        "required": False,
        "what": "The research / customer run tracker: what each run is for, who it is for and how many "
                "GPU-hours were planned. A run_id match here classifies a job with no model call.",
        "fields": {"required": ["run_id", "bucket"],
                   "optional": ["customer", "team", "planned_gpu_hours", "description"]},
    },
    "customers": {
        "required": False,
        "what": "Customer list (id and display name). The classifier can only assign a job to a customer on "
                "this list or in the run registry / tag map.",
        "fields": {"required": ["customer"], "optional": ["display_name", "aliases", "discount_pct"]},
    },
    "customer_revenue": {
        "required": False,
        "what": "Recognised revenue per customer per month. Enables gross margin on the Customers tab.",
        "fields": {"required": ["month", "customer", "revenue_usd"], "optional": []},
    },
    "token_usage": {
        "required": False,
        "what": "What each customer used, by month, model and product (train / eval / deploy / grade): token "
                "counts by type, plus sandbox CPU-hours and GiB-hours and trace storage. Priced at the price list "
                "less the customer's discount, this is usage-billed revenue.",
        "fields": {"required": ["month", "customer", "product"],
                   "optional": ["model", "prefill_tokens", "cached_prefill_tokens", "cache_write_tokens", "sample_tokens",
                                "train_tokens", "cpu_hours", "gib_hours", "storage_gb"]},
    },
    "price_list": {
        "required": False,
        "what": "Price per million tokens for every model, by token type. A copy of the public pricing page ships "
                "in reference/trajectory_pricing.csv.",
        "fields": {"required": ["slug", "prefill", "cached_prefill", "sample"],
                   "optional": ["model_name", "kind", "cache_write", "train"]},
    },
    "api_spend": {
        "required": False,
        "what": "What third-party model providers charged for evaluation / grader tokens resold to customers. "
                "Without a customer column, the cost is split by each customer's billed tokens on that model.",
        "fields": {"required": ["month", "model", "amount_usd"], "optional": ["vendor", "customer"]},
    },
    "budget": {
        "required": False,
        "what": "Compute budget per month per bucket. Enables budget variance checks and the Forecast comparison.",
        "fields": {"required": ["month", "bucket", "budget_usd"], "optional": []},
    },
    "tag_map": {
        "required": False,
        "what": "Finance-maintained rules: a tag pattern -> bucket / customer / team. Checked before any "
                "model is called. A starter file ships in reference/.",
        "fields": {"required": ["field", "pattern", "bucket"], "optional": ["customer", "team", "note"]},
    },
}

# Names we try automatically, in order, when mapping a team's columns to the standard field.
SYNONYMS = {
    "date": ["date", "usage_date", "day", "ds", "start_date", "event_date"],
    "provider": ["provider", "vendor", "cloud", "supplier"],
    "gpu_type": ["gpu_type", "gpu", "instance_type", "sku", "accelerator", "gpu_model"],
    "gpu_hours": ["gpu_hours", "gpu_hrs", "hours", "usage_hours", "gpu_h"],
    "job_id": ["job_id", "job", "workload_id", "pod_id", "slurm_job_id", "id"],
    "cluster": ["cluster", "cluster_name", "region"],
    "namespace": ["namespace", "k8s_namespace", "partition", "queue"],
    "job_name": ["job_name", "name", "workload_name"],
    "project_tag": ["project_tag", "project", "tag", "label", "cost_center"],
    "submitted_by": ["submitted_by", "user", "owner", "username", "created_by"],
    "team": ["team", "group", "org_unit"],
    "run_id": ["run_id", "run", "experiment_id", "wandb_run_id"],
    "pricing_type": ["pricing_type", "pricing", "purchase_type", "capacity_type"],
    "month": ["month", "billing_month", "period", "invoice_month"],
    "hours_billed": ["hours_billed", "billed_hours", "quantity", "gpu_hours", "hours"],
    "amount_usd": ["amount_usd", "amount", "line_total", "total_usd", "cost_usd"],
    "invoice_id": ["invoice_id", "invoice", "invoice_number"],
    "line_type": ["line_type", "charge_type", "type", "description"],
    "rate_per_gpu_hour": ["rate_per_gpu_hour", "rate", "unit_price", "price_per_hour"],
    "credits_usd": ["credits_usd", "credits", "credit"],
    "start_date": ["start_date", "contract_start", "effective_date", "start"],
    "end_date": ["end_date", "contract_end", "expiry_date", "end"],
    "committed_gpus": ["committed_gpus", "reserved_gpus", "gpus", "committed_units"],
    "contract_id": ["contract_id", "contract", "agreement_id"],
    "overage_rate": ["overage_rate", "on_demand_rate", "burst_rate"],
    "notice_days": ["notice_days", "notice_period_days", "notice"],
    "auto_renew": ["auto_renew", "autorenew", "renews"],
    "bucket": ["bucket", "purpose", "category", "workload_type"],
    "customer": ["customer", "customer_id", "client", "account"],
    "planned_gpu_hours": ["planned_gpu_hours", "budget_gpu_hours", "planned_hours"],
    "description": ["description", "notes", "summary"],
    "display_name": ["display_name", "name", "customer_name"],
    "aliases": ["aliases", "alias", "codenames"],
    "revenue_usd": ["revenue_usd", "revenue", "amount_usd", "amount"],
    "budget_usd": ["budget_usd", "budget", "amount_usd", "amount"],
    "field": ["field", "match_field", "tag_field"],
    "pattern": ["pattern", "match", "glob", "tag"],
    "note": ["note", "notes", "comment"],
    "model": ["model", "model_slug", "slug", "base_model"],
    "product": ["product", "usage_type", "kind", "workload"],
    "prefill_tokens": ["prefill_tokens", "input_tokens", "prompt_tokens"],
    "cached_prefill_tokens": ["cached_prefill_tokens", "cached_input_tokens", "cached_tokens"],
    "cache_write_tokens": ["cache_write_tokens", "cache_creation_tokens"],
    "sample_tokens": ["sample_tokens", "output_tokens", "completion_tokens"],
    "train_tokens": ["train_tokens", "training_tokens"],
    "cpu_hours": ["cpu_hours", "sandbox_cpu_hours"],
    "gib_hours": ["gib_hours", "memory_gib_hours", "sandbox_gib_hours"],
    "storage_gb": ["storage_gb", "trace_storage_gb", "gb_month"],
    "slug": ["slug", "model_slug", "model_id"],
    "model_name": ["model_name", "model", "name", "display_name"],
    "prefill": ["prefill", "input_price", "prefill_price"],
    "cached_prefill": ["cached_prefill", "cached_input_price"],
    "cache_write": ["cache_write", "cache_write_price"],
    "sample": ["sample", "output_price", "sample_price"],
    "train": ["train", "train_price"],
    "kind": ["kind", "model_kind", "type"],
    "vendor": ["vendor", "provider", "supplier"],
    "discount_pct": ["discount_pct", "discount", "price_discount"],
}

DATE_FIELDS = {"date", "start_date", "end_date"}
MONTH_FIELDS = {"month"}
NUMERIC_FIELDS = {"gpu_hours", "hours_billed", "amount_usd", "rate_per_gpu_hour", "credits_usd", "committed_gpus",
                  "overage_rate", "notice_days", "planned_gpu_hours", "revenue_usd", "budget_usd", "discount_pct",
                  "prefill_tokens", "cached_prefill_tokens", "cache_write_tokens", "sample_tokens", "train_tokens",
                  "cpu_hours", "gib_hours", "storage_gb", "prefill", "cached_prefill", "cache_write", "sample", "train"}
BOOL_FIELDS = {"auto_renew"}
LOWER_FIELDS = {"provider", "gpu_type", "bucket", "customer", "line_type", "pricing_type", "field", "model", "slug",
                "product", "kind", "vendor"}
PRODUCTS = ["train", "eval", "deploy", "grade", "sandbox", "storage"]

# The buckets every GPU-hour ends up in. 'idle_reserved' is never classified: it is the reserved
# capacity nobody used, derived from contracts. 'unallocated' is what the classifier couldn't place.
BUCKETS = {
    "customer_post_training": ("Customer post-training", "COGS",
                               "Training or fine-tuning a model for a named customer (RL, SFT, continual-learning updates)."),
    "customer_inference": ("Customer inference", "COGS",
                           "Serving a customer's deployed model in production."),
    "customer_evals": ("Customer evals", "COGS",
                       "Evaluating or grading a customer's model or production data before an update ships."),
    "research_training": ("Research training", "R&D",
                          "Internal research runs: new methods, ablations, base-model experiments. No customer."),
    "research_evals": ("Research evals", "R&D",
                       "Internal benchmarks and evals of research checkpoints. No customer."),
    "platform_dev": ("Platform & dev", "R&D",
                     "Engineering: CI, staging, dev notebooks, load tests, infrastructure work."),
    "idle_reserved": ("Idle reserved capacity", "R&D",
                      "Reserved GPUs that ran nothing. Derived from contracts, never classified."),
    "unallocated": ("Unallocated", "Unassigned",
                    "Usage the rules, Jev and the LLM fallback could not place. Needs a person."),
}
CLASSIFIABLE = [b for b in BUCKETS if b not in ("idle_reserved", "unallocated")]
CUSTOMER_BUCKETS = ["customer_post_training", "customer_inference", "customer_evals"]
TAG_FIELDS = ["namespace", "job_name", "project_tag", "submitted_by", "run_id", "cluster"]


def fields_for(source):
    spec = SOURCES[source]["fields"]
    return spec["required"], spec["optional"]


def auto_match(standard, available):
    """Return the first available column whose normalized name matches a synonym."""
    norm = {c.lower().replace(" ", "_").replace("-", "_").replace(".", "_"): c for c in available}
    for cand in SYNONYMS.get(standard, [standard]):
        if cand in norm:
            return norm[cand]
    return None
