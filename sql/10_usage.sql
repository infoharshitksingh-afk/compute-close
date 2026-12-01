-- 10_usage.sql
-- Usage rows joined to their classification (bucket, customer, team, method). Nothing is dropped
-- or de-duplicated here: duplicates and gaps are reported by the checks, not silently fixed.

CREATE OR REPLACE TABLE usage_rows AS
SELECT u.date, date_trunc('month', u.date)::DATE AS month, u.provider, u.gpu_type, u.gpu_hours, u.job_id, u.run_id,
       COALESCE(u.model, '') AS model,
       lower(COALESCE(u.namespace, '')) || '|' || lower(COALESCE(u.job_name, '')) || '|' || lower(COALESCE(u.project_tag, ''))
         || '|' || lower(COALESCE(u.submitted_by, '')) || '|' || lower(COALESCE(u.run_id, '')) || '|' || lower(COALESCE(u.cluster, '')) AS tag_key
FROM src_compute_usage u
WHERE u.date IS NOT NULL AND u.gpu_hours IS NOT NULL;

CREATE OR REPLACE TABLE usage_class AS
SELECT r.*, COALESCE(c.bucket, 'unallocated') AS bucket, COALESCE(NULLIF(c.customer, ''), '') AS customer,
       COALESCE(NULLIF(c.team, ''), 'unassigned') AS team, COALESCE(c.method, 'unallocated') AS method,
       COALESCE(c.needs_review, TRUE) AS needs_review
FROM usage_rows r LEFT JOIN job_class c USING (tag_key);

-- Daily totals per pool, used for the missing-day check and utilization.
CREATE OR REPLACE TABLE usage_pool_day AS
SELECT date, month, provider, gpu_type, SUM(gpu_hours) AS gpu_hours FROM usage_class GROUP BY ALL;
