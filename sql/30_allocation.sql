-- 30_allocation.sql
-- Every dollar of expected compute cost, split by bucket / customer / team. The rows sum exactly
-- to pool_month.expected_cost: job hours x the pool's rate, plus one idle_reserved row per pool.

CREATE OR REPLACE TABLE alloc AS
SELECT u.month, u.provider, u.gpu_type, u.bucket, u.customer, u.team, u.method,
       SUM(u.gpu_hours) AS gpu_hours, SUM(u.gpu_hours * COALESCE(r.alloc_rate, 0)) AS cost_usd, u.model
FROM usage_class u JOIN pool_rate r USING (month, provider, gpu_type)
GROUP BY ALL
UNION ALL
SELECT month, provider, gpu_type, 'idle_reserved', '', 'unassigned', 'derived', idle_hours, idle_cost, ''
FROM pool_month WHERE idle_hours > 0;

CREATE OR REPLACE TABLE alloc_window AS
SELECT a.* FROM alloc a, p WHERE a.month BETWEEN p.window_start AND p.as_of_month;
