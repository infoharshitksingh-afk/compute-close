-- 20_capacity.sql
-- What each pool (provider x GPU type) should cost in each month, from contracts and the rate card.
--
-- Rules (see LOGIC_REVIEW.md, confirm each with the provider contracts):
--   * Reserved hours = committed GPUs x 24 for every day the contract is active. They are paid
--     whether used or not.
--   * Usage is netted against the reservation per MONTH. Hours above it are billed at the
--     contract's overage_rate, or the rate card if the contract has none.
--   * A pool with no contract is billed entirely at the rate card (on demand).
--   * Idle hours = reserved hours not used. Their cost is reported as its own bucket, never hidden
--     inside the cost of the jobs that did run.

CREATE OR REPLACE TABLE cal AS
SELECT CAST(d AS DATE) AS date, date_trunc('month', d)::DATE AS month
FROM range(
    (SELECT LEAST(MIN(date), (SELECT window_start FROM p)) FROM usage_rows)::TIMESTAMP,
    (SELECT as_of_end FROM p)::TIMESTAMP + INTERVAL 1 DAY, INTERVAL 1 DAY) t(d);

CREATE OR REPLACE TABLE reserved_day AS
SELECT c.date, c.month, k.provider, k.gpu_type,
       SUM(k.committed_gpus * 24) AS reserved_hours,
       SUM(k.committed_gpus * 24 * k.rate_per_gpu_hour) AS reserved_cost,
       MAX(k.overage_rate) AS overage_rate
FROM cal c JOIN src_vendor_contracts k ON c.date BETWEEN k.start_date AND k.end_date
GROUP BY ALL;

CREATE OR REPLACE TABLE pools AS
SELECT DISTINCT provider, gpu_type FROM (
    SELECT provider, gpu_type FROM usage_rows UNION SELECT provider, gpu_type FROM reserved_day
    UNION SELECT provider, gpu_type FROM src_provider_invoices WHERE gpu_type IS NOT NULL)
WHERE provider IS NOT NULL AND gpu_type IS NOT NULL;

CREATE OR REPLACE TABLE pool_month AS
WITH m AS (SELECT DISTINCT month FROM cal),
grid AS (SELECT m.month, pl.provider, pl.gpu_type FROM m, pools pl),
res AS (SELECT month, provider, gpu_type, SUM(reserved_hours) AS reserved_hours, SUM(reserved_cost) AS reserved_cost,
               MAX(overage_rate) AS overage_rate FROM reserved_day GROUP BY ALL),
used AS (SELECT month, provider, gpu_type, SUM(gpu_hours) AS used_hours FROM usage_rows GROUP BY ALL),
x AS (
    SELECT g.month, g.provider, g.gpu_type,
           COALESCE(r.reserved_hours, 0) AS reserved_hours, COALESCE(r.reserved_cost, 0) AS reserved_cost,
           COALESCE(u.used_hours, 0) AS used_hours,
           CASE WHEN COALESCE(r.reserved_hours, 0) > 0 THEN r.reserved_cost / r.reserved_hours END AS reserved_rate,
           COALESCE(r.overage_rate, rc.rate_per_gpu_hour) AS over_rate
    FROM grid g LEFT JOIN res r USING (month, provider, gpu_type) LEFT JOIN used u USING (month, provider, gpu_type)
    LEFT JOIN rate_card rc USING (provider, gpu_type)
)
SELECT *,
       GREATEST(used_hours - reserved_hours, 0) AS over_hours,
       GREATEST(reserved_hours - used_hours, 0) AS idle_hours,
       GREATEST(used_hours - reserved_hours, 0) * over_rate AS over_cost,
       GREATEST(reserved_hours - used_hours, 0) * COALESCE(reserved_rate, 0) AS idle_cost,
       reserved_cost + COALESCE(GREATEST(used_hours - reserved_hours, 0) * over_rate, 0) AS expected_cost,
       GREATEST(reserved_hours, used_hours) AS billable_hours,
       (used_hours > reserved_hours AND over_rate IS NULL) AS rate_missing
FROM x
WHERE reserved_hours > 0 OR used_hours > 0;

-- Cost per GPU-hour of the jobs that ran: reserved hours at the contract rate, overage on top.
CREATE OR REPLACE TABLE pool_rate AS
SELECT month, provider, gpu_type,
       CASE WHEN used_hours > 0 THEN (expected_cost - idle_cost) / used_hours END AS alloc_rate
FROM pool_month;
