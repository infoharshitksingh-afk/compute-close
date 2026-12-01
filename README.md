# Compute close: GPU usage → invoices → Excel close pack

> **Independent work sample. Not affiliated with or endorsed by Trajectory.**
>
> **Everything in this repo runs on SYNTHETIC data.** The providers (Northbeam, Cobalt, Stratus), customers
> (Lexora, Meridian, Quantfin, Beacon, Ferrous), people, contracts, invoices, revenue and budgets in
> `examples/` are invented by `examples/generate_example_data.py`. No real company's data was used.
> In the example run, Jev and the LLM run in **simulated** mode (no API keys), and every simulated
> answer is labelled "simulated" in the workbook. To run on real data you need the inputs and API keys below.

A monthly close for a lab that buys GPU time from several providers and spends it on customer work,
research and platform. It reconciles usage to invoices and contracts, puts every dollar in a bucket
(classifying untagged jobs with **Jev first, an LLM only when Jev is unsure**), and produces an Excel
pack with spend, utilization, commitments, customer gross margin, a forecast and runway.

Rebuilt from [jev-close-template](https://github.com/infoharshitksingh-afk/jev-close-template), which closed
the revenue side of a usage-based API. This version closes the cost side.

A sample output is in `examples/sample_output/Compute_Close_2026-11_SYNTHETIC.xlsx`.

## What you need to run it

### Software

| | Needed for |
|---|---|
| Python 3.10+ | everything |
| `pip install -r requirements.txt` (duckdb, pandas, openpyxl, pyyaml) | everything |
| `sqlalchemy` + your database driver | only if a source is a warehouse query (`type: sql`) |
| LibreOffice | only for the tests that recalculate the workbook; Excel recalculates on open |

### Data

| Input | Required? | Typical source |
|---|---|---|
| GPU usage, one row per job per day (date, provider, GPU type, GPU-hours, job id, plus any tags) | **Yes** | Scheduler (Slurm / Kubernetes) or provider usage exports |
| Provider invoice lines (month, provider, hours billed, amount) | **Yes** | Provider invoices / billing exports |
| Compute contracts (reserved GPUs, rate, term, notice period) | Recommended | Contract tracker |
| Run registry, customer list, customer revenue, compute budget | Optional | W&B / run tracker, CRM, accounting, budget |
| Tag rules (`reference/tag_map.csv`) | Optional | Maintained by finance |

The empty CSVs in `data/` show every expected column. Your own column names are fine: `setup` maps them.

### APIs (for classifying untagged jobs)

| API | Env variable | Used for | Without it |
|---|---|---|---|
| **Jev** (TypeSafe System One API, `https://api.typesafe.ai/v1/systemone`, model `jev-latest`) | `JEV_API_KEY` | First-pass classification: two choice questions per job (bucket, customer) with a probability | set `classifier.jev.mode: off` (everything not matched by rules goes to the LLM) or `simulated` (demo only) |
| **LLM** (Anthropic Messages API, `claude-haiku-4-5` by default) | `ANTHROPIC_API_KEY` | Only jobs Jev answered below the threshold | set `classifier.llm.mode: off` (those jobs become Unallocated for review) |

Keys are read from environment variables, never from the config file. Only job tags (job name,
namespace, project, submitter, run id) are sent to the APIs, never job content. Classification is
cached per tag set, so a month usually costs cents: the run reports the exact model cost on the
Classification tab. With both modes `off`, the close still runs on the registry and tag rules alone.

## Try it on the example data (2 minutes)

```bash
pip install -r requirements.txt
python computeclose.py example
```

Open `examples/outputs/Compute_Close_2026-11.xlsx`. The example data has seven planted problems
(a rate billed above contract, an overage line for hours never used, a missing export day, a
duplicated export, a run 26% over plan, research over budget, a contract notice date two days out).
The Checks tab finds all of them.

## Use it on your data

Two ways in:

**A. Run it.** Drop exports into `data/` (the empty CSVs show the columns) or point at your warehouse:

```bash
python computeclose.py setup      # asks where each source lives and maps your column names
python computeclose.py validate   # loads everything, reports gaps (unpriced GPU types, unknown buckets...)
export JEV_API_KEY=...  ANTHROPIC_API_KEY=...
python computeclose.py run        # closes the last complete month (or --as-of 2026-11)
```

**B. Paste it.** Open `template/Compute_Close_Template.xlsx`, set `Data_Params!B2` to the month, and paste
into the grey `Data_` tabs. The Start tab's data-health panel says what's missing or won't tie
(months typed as text, unknown buckets, customers missing from the list).

| Source | Needed? | What it unlocks |
|---|---|---|
| `compute_usage` | **Required** | Everything. One row per job per day, with whatever tags the scheduler keeps. |
| `provider_invoices` | **Required** | Invoice checks: hours, amounts, rates. |
| `vendor_contracts` | Optional | Reserved vs used, idle cost, rate checks, notice deadlines, forecast capacity. |
| `run_registry` | Optional | Classifies runs with no model call; planned vs actual GPU-hours. |
| `customers` | Optional | The customer list Jev chooses from. |
| `customer_revenue` | Optional | Gross margin per customer. |
| `budget` | Optional | Budget variance and forecast comparison. |
| `tag_map` | Optional | Finance-owned rules (`reference/tag_map.csv`), checked before any model. |

## How a job gets a bucket

```
run_id in the registry?      → registry       (no model call)
a tag_map pattern matches?   → rule           (no model call)
same tag set seen last month?→ cache          (no model call)
Jev: two choice questions    → accepted at ≥ 80% (bucket and customer both)
below 80%                    → LLM with the submitter's history; accepted at ≥ 60%, marked for review
still nothing                → unallocated    (listed on the Classification tab)
```

Buckets: customer post-training, customer inference, customer evals (COGS); research training,
research evals, platform & dev (R&D); idle reserved capacity (derived from contracts); unallocated.

Fixing a job on the Classification tab writes the `tag_map` line to add, so the same job never
reaches a model again. On the example data: 2,112 jobs, 1,594 distinct tag sets, 1,343 placed by
rules or the registry, 46 by Jev, 88 by the LLM, 117 left unallocated (1.3% of spend).

## What runs, in order

```
sources → lib/classify.py      registry → rules → cache → Jev → LLM
        → sql/10_usage.sql      usage joined to its bucket
        → sql/20_capacity.sql   reserved vs used per pool and month, expected cost
        → sql/30_allocation.sql every dollar to a bucket / customer / team (+ idle)
        → sql/40_analytics.sql  invoices, runs, classification log
        → sql/50_checks.sql     13 fixed checks
        → Data_ tabs → outputs/Compute_Close_YYYY-MM.xlsx (+ CSVs and a close JSON)
```

## The workbook

| Tab | Answers |
|---|---|
| Start | How to load data, and a data-health panel |
| Summary | This month vs last: cost, invoices, utilization, COGS vs R&D, margin, close status, top flags |
| Checks | Does usage tie to invoices and contracts? Explanation and owner columns for each flag |
| Spend | Expected cost by provider and pool, invoiced vs expected, GPU-hours, 12 months |
| Allocation | By bucket (COGS / R&D) and team, 12 months; this month vs budget |
| Customers | Revenue, compute by bucket, gross margin, loaded margin; 12-month margin heatmap |
| Utilization | Reserved vs used per pool, idle $, on-demand hours that could have used idle capacity |
| Commitments | Every contract, notice deadline, what's still owed, a suggested action |
| Forecast | Next 3 months low / base / high vs budget, renewals on/off, runway |
| Runs | Registry runs: planned vs actual GPU-hours |
| Classification | Method mix and cost; every model-placed or unallocated job with Jev / LLM answers |
| Overrides | Growth, overflow rate, renewals, cash, burn, overhead loading: validated, one master switch |

All numbers enter through `Data_` tabs; report tabs are formulas only. Read
**[LOGIC_REVIEW.md](LOGIC_REVIEW.md)** before trusting the numbers.

## Tests

```bash
python tests/run_tests.py
```

Checks every planted problem is caught, classifier accuracy against the synthetic ground truth,
the live Jev/LLM code path against a local mock server, Excel-vs-SQL parity (LibreOffice), and a
hand-pasted dataset in the blank template.

## Security

- `outputs/` and `config.yaml` are git-ignored; they hold customer names and revenue.
- API keys and database passwords come from environment variables, never the config file.
- The classifier sends job tags (names, namespaces, submitter) to Jev / the LLM, never job content.

MIT license.
