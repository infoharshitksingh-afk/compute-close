-- 40_analytics.sql
-- Invoice roll-ups, runs, classification summary and the lists the workbook reads.

CREATE OR REPLACE TABLE inv_lines AS
SELECT month, provider, gpu_type, invoice_id, COALESCE(line_type, CASE WHEN gpu_type IS NULL THEN 'other' ELSE 'compute' END) AS line_type,
       COALESCE(hours_billed, 0) AS hours_billed, COALESCE(amount_usd, 0) AS amount_usd, COALESCE(credits_usd, 0) AS credits_usd,
       COALESCE(rate_per_gpu_hour, CASE WHEN hours_billed > 0 THEN amount_usd / hours_billed END) AS rate
FROM src_provider_invoices WHERE month IS NOT NULL AND provider IS NOT NULL;

-- GPU lines per pool and month; lines with no GPU type are 'other charges' (storage, network...).
CREATE OR REPLACE TABLE inv_pool AS
SELECT month, provider, gpu_type, SUM(hours_billed) AS hours_billed, SUM(amount_usd) - SUM(credits_usd) AS amount_usd
FROM inv_lines WHERE gpu_type IS NOT NULL GROUP BY ALL;

CREATE OR REPLACE TABLE inv_other AS
SELECT month, provider, string_agg(DISTINCT line_type, ', ') AS line_types, SUM(amount_usd) - SUM(credits_usd) AS amount_usd
FROM inv_lines WHERE gpu_type IS NULL GROUP BY ALL;

-- One row per pool-month for the workbook: what we expected vs what was invoiced.
CREATE OR REPLACE TABLE pool_out AS
SELECT pm.month, pm.provider, pm.gpu_type, pm.reserved_hours, pm.used_hours, pm.over_hours, pm.idle_hours,
       pm.reserved_cost, pm.over_cost, pm.idle_cost, pm.expected_cost, pm.billable_hours,
       COALESCE(i.hours_billed, 0) AS invoiced_hours, COALESCE(i.amount_usd, 0) AS invoiced_usd
FROM pool_month pm LEFT JOIN inv_pool i USING (month, provider, gpu_type), p
WHERE pm.month BETWEEN p.window_start AND p.as_of_month;

-- Runs in the registry: planned vs actual GPU-hours over the run's whole life.
CREATE OR REPLACE TABLE runs_out AS
WITH act AS (
    SELECT lower(u.run_id) AS rid, SUM(u.gpu_hours) AS actual_gpu_hours, SUM(u.gpu_hours * r.alloc_rate) AS cost_usd,
           SUM(u.gpu_hours * r.alloc_rate) FILTER (WHERE u.month = (SELECT as_of_month FROM p)) AS cost_asof,
           MIN(u.date) AS first_date, MAX(u.date) AS last_date
    FROM usage_class u JOIN pool_rate r USING (month, provider, gpu_type) WHERE u.run_id IS NOT NULL GROUP BY 1)
SELECT g.run_id, lower(g.bucket) AS bucket, COALESCE(g.customer, '') AS customer, COALESCE(g.team, '') AS team,
       g.planned_gpu_hours, a.actual_gpu_hours, a.cost_usd, COALESCE(a.cost_asof, 0) AS cost_asof, a.first_date, a.last_date,
       g.description
FROM src_run_registry g JOIN act a ON lower(g.run_id) = a.rid, p
WHERE a.last_date >= p.as_of_month - INTERVAL 1 MONTH
ORDER BY (a.last_date >= p.as_of_month) DESC, COALESCE(a.cost_asof, 0) DESC, a.cost_usd DESC;

-- Classification log for the workbook: biggest first, the ones that need a person on top.
CREATE OR REPLACE TABLE class_out AS
WITH h AS (SELECT tag_key, SUM(gpu_hours) AS hours_asof FROM usage_class, p WHERE month = p.as_of_month GROUP BY 1),
c AS (SELECT tag_key, SUM(u.gpu_hours * r.alloc_rate) AS cost_asof
      FROM usage_class u JOIN pool_rate r USING (month, provider, gpu_type), p WHERE u.month = p.as_of_month GROUP BY 1)
SELECT j.job_name, j.namespace, j.project_tag, j.submitted_by, j.run_id, j.bucket, j.customer, j.team, j.method,
       TRY_CAST(j.confidence AS DOUBLE) AS confidence, j.jev_bucket, TRY_CAST(j.jev_probability AS DOUBLE) AS jev_probability,
       j.llm_bucket, TRY_CAST(j.llm_confidence AS DOUBLE) AS llm_confidence, CAST(j.needs_review AS BOOLEAN) AS needs_review,
       COALESCE(h.hours_asof, 0) AS gpu_hours_asof, COALESCE(c.cost_asof, 0) AS cost_asof, j.reason
FROM job_class j LEFT JOIN h USING (tag_key) LEFT JOIN c USING (tag_key)
ORDER BY (j.method = 'unallocated') DESC, CAST(j.needs_review AS BOOLEAN) DESC, (j.method IN ('jev', 'llm')) DESC, cost_asof DESC;

-- Classification cost and mix in the as-of month, by method.
CREATE OR REPLACE TABLE class_method AS
SELECT method, COUNT(DISTINCT tag_key) AS tag_sets, SUM(gpu_hours) AS gpu_hours,
       SUM(gpu_hours * r.alloc_rate) AS cost_usd
FROM usage_class u JOIN pool_rate r USING (month, provider, gpu_type), p WHERE u.month = p.as_of_month GROUP BY 1;

-- Customers: every id seen anywhere, with a display name when one is known.
CREATE OR REPLACE TABLE customer_list AS
WITH ids AS (SELECT customer FROM alloc_window WHERE customer <> '' UNION SELECT customer FROM src_customer_revenue
             UNION SELECT customer FROM src_customers)
SELECT i.customer, COALESCE(MAX(c.display_name), i.customer) AS display_name,
       COALESCE((SELECT SUM(revenue_usd) FROM src_customer_revenue r, p WHERE r.customer = i.customer AND r.month = p.as_of_month), 0) AS rev_asof
FROM ids i LEFT JOIN src_customers c USING (customer) WHERE i.customer IS NOT NULL
GROUP BY i.customer ORDER BY rev_asof DESC, i.customer;
