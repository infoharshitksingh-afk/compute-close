-- 50_checks.sql
-- Reconciliation and data-quality checks. Each row has a status:
--   PASS  the numbers tie          FLAG  a person needs to look
--   INFO  not an error, but the COO should know      SKIP  the source isn't connected
-- These are fixed rules: an agent or a person may explain a FLAG, never change one.

CREATE OR REPLACE TABLE checks AS
WITH win AS (SELECT DISTINCT month FROM cal, p WHERE month BETWEEN p.window_start AND p.as_of_month),
loaded AS (SELECT source FROM source_status WHERE loaded),
po AS (SELECT * FROM pool_out),
c1 AS (
    SELECT 1 AS check_no, 'No duplicate usage rows (same job, day, GPU type)' AS check_name, 'reporting window' AS scope,
           0.0 AS expected, CAST(COALESCE(SUM(n - 1), 0) AS DOUBLE) AS actual,
           COALESCE(SUM(extra_hours * rate), 0) AS usd_impact,
           CASE WHEN COALESCE(SUM(n - 1), 0) = 0 THEN 'PASS' ELSE 'FLAG' END AS status,
           COALESCE(SUM(n - 1), 0) || ' duplicate rows, ' || round(COALESCE(SUM(extra_hours), 0)) || ' GPU-hours counted twice'
             || COALESCE(' (' || array_to_string(list_slice(list_sort(list(DISTINCT provider || ' ' || strftime(date, '%Y-%m-%d'))), 1, 5), ', ') || ')', '') AS detail
    FROM (SELECT u.job_id, u.date, u.provider, u.gpu_type, COUNT(*) AS n, SUM(u.gpu_hours) - MAX(u.gpu_hours) AS extra_hours,
                 MAX(r.alloc_rate) AS rate
          FROM usage_class u JOIN pool_rate r USING (month, provider, gpu_type), p
          WHERE u.month BETWEEN p.window_start AND p.as_of_month
          GROUP BY 1, 2, 3, 4 HAVING COUNT(*) > 1)
),
c2 AS (
    -- Only days with a reservation: an on-demand pool can legitimately have quiet days.
    SELECT 2, 'No missing days in each provider''s usage export', provider || ' ' || gpu_type,
           CAST(n_days AS DOUBLE), CAST(n_with AS DOUBLE), 0.0,
           CASE WHEN n_with = n_days THEN 'PASS' ELSE 'FLAG' END,
           CASE WHEN n_with = n_days THEN 'Usage on every day the pool was reserved'
                ELSE (n_days - n_with) || ' reserved day(s) with no usage at all: ' || missing
                     || '. A gap usually means a failed export, not a quiet day.' END
    FROM (SELECT a.provider, a.gpu_type, COUNT(*) AS n_days, COUNT(d.date) AS n_with,
                 array_to_string(list_slice(list_sort(list(strftime(a.date, '%Y-%m-%d')) FILTER (WHERE d.date IS NULL)), 1, 10), ', ')
                   || CASE WHEN COUNT(*) - COUNT(d.date) > 10 THEN ' ...' ELSE '' END AS missing
          FROM (SELECT r.date, r.provider, r.gpu_type FROM reserved_day r, p
                WHERE r.date BETWEEN p.window_start AND p.as_of_end
                  AND r.date <= (SELECT MAX(date) FROM usage_rows)) a
          LEFT JOIN usage_pool_day d USING (date, provider, gpu_type)
          GROUP BY 1, 2)
),
c3 AS (
    SELECT 3, 'Every GPU-hour has a price (contract or rate card)', 'reporting window',
           0.0, COALESCE(SUM(over_hours) FILTER (WHERE rate_missing), 0), 0.0,
           CASE WHEN COUNT(*) FILTER (WHERE rate_missing) = 0 THEN 'PASS' ELSE 'FLAG' END,
           COALESCE(string_agg(CASE WHEN rate_missing THEN provider || ' ' || gpu_type || ' ' || strftime(month, '%Y-%m') END, ', '),
                    'All usage priced') || CASE WHEN COUNT(*) FILTER (WHERE rate_missing) > 0
                    THEN ': add the rate to rate_card in config.yaml. These hours are costed at $0 until then.' ELSE '' END
    FROM pool_month, p WHERE month BETWEEN p.window_start AND p.as_of_month
),
c4 AS (
    SELECT 4, 'Invoiced GPU-hours tie to metered hours', provider || ' ' || gpu_type || ' ' || strftime(month, '%Y-%m'),
           billable_hours, invoiced_hours, (invoiced_hours - billable_hours) * COALESCE(NULLIF(expected_cost, 0) / NULLIF(billable_hours, 0), 0),
           CASE WHEN invoiced_hours = 0 AND expected_cost > 0 THEN 'FLAG'
                WHEN ABS(invoiced_hours - billable_hours) <= (SELECT tol_hours FROM p) * GREATEST(billable_hours, 1) THEN 'PASS' ELSE 'FLAG' END,
           CASE WHEN invoiced_hours = 0 AND expected_cost > 0 THEN 'No invoice for a pool with usage or a reservation'
                ELSE 'Billable = reserved hours, or metered hours if higher. Difference: '
                     || CAST(round(invoiced_hours - billable_hours) AS BIGINT) || ' GPU-hours' END
    FROM po WHERE 'provider_invoices' IN (SELECT source FROM loaded)
),
c5 AS (
    SELECT 5, 'Invoiced $ ties to expected cost', provider || ' ' || gpu_type || ' ' || strftime(month, '%Y-%m'),
           expected_cost, invoiced_usd, invoiced_usd - expected_cost,
           CASE WHEN ABS(invoiced_usd - expected_cost) <= (SELECT tol_amount FROM p) * GREATEST(expected_cost, 1) THEN 'PASS' ELSE 'FLAG' END,
           'Expected = reserved x contract rate + overage x overage rate (or rate card)'
    FROM po WHERE 'provider_invoices' IN (SELECT source FROM loaded) AND invoiced_hours > 0
),
c6 AS (
    SELECT 6, 'Invoice rates match the contract / rate card', provider || ' ' || gpu_type || ' ' || strftime(month, '%Y-%m') || ' ' || line_type,
           ROUND(exp_rate, 4), ROUND(rate, 4), (rate - exp_rate) * hours_billed,
           CASE WHEN ABS(rate - exp_rate) <= (SELECT tol_rate FROM p) THEN 'PASS' ELSE 'FLAG' END,
           '$ per GPU-hour on the invoice line vs the rate we agreed'
             || CASE WHEN is_res THEN ' (contract matched on reserved hours)' ELSE ' (overage / rate card)' END
    FROM (
        SELECT l.*, l.line_type IN ('reserved', 'commit', 'committed') AS is_res,
               CASE WHEN l.line_type IN ('reserved', 'commit', 'committed') THEN
                    (SELECT k.rate_per_gpu_hour FROM src_vendor_contracts k
                     WHERE k.provider = l.provider AND k.gpu_type = l.gpu_type
                       AND k.start_date <= l.month + INTERVAL 1 MONTH - INTERVAL 1 DAY AND k.end_date >= l.month
                     ORDER BY ABS(k.committed_gpus * 24 * (date_diff('day', GREATEST(k.start_date, l.month),
                                  LEAST(k.end_date, CAST(l.month + INTERVAL 1 MONTH - INTERVAL 1 DAY AS DATE))) + 1) - l.hours_billed),
                              ABS(k.rate_per_gpu_hour - l.rate) LIMIT 1)
                    ELSE pm.over_rate END AS exp_rate
        FROM inv_lines l JOIN pool_month pm USING (month, provider, gpu_type), p
        WHERE l.month BETWEEN p.window_start AND p.as_of_month AND l.hours_billed > 0
          AND l.line_type IN ('reserved', 'commit', 'committed', 'overage', 'on_demand', 'on-demand', 'burst'))
    WHERE exp_rate IS NOT NULL
),
c7 AS (
    SELECT 7, 'Non-GPU invoice charges (storage, network, support)', provider || ' ' || strftime(month, '%Y-%m'),
           0.0, amount_usd, amount_usd, 'INFO', 'Not in GPU cost: ' || line_types || '. Book separately.'
    FROM inv_other, p WHERE month = p.as_of_month
),
c8 AS (
    SELECT 8, 'Unallocated share of spend is small', strftime(p.as_of_month, '%Y-%m'),
           p.unalloc_thr, COALESCE(SUM(cost_usd) FILTER (WHERE bucket = 'unallocated') / NULLIF(SUM(cost_usd) FILTER (WHERE bucket <> 'idle_reserved'), 0), 0),
           COALESCE(SUM(cost_usd) FILTER (WHERE bucket = 'unallocated'), 0),
           CASE WHEN COALESCE(SUM(cost_usd) FILTER (WHERE bucket = 'unallocated') / NULLIF(SUM(cost_usd) FILTER (WHERE bucket <> 'idle_reserved'), 0), 0)
                     <= p.unalloc_thr THEN 'PASS' ELSE 'FLAG' END,
           'Spend the rules, Jev and the LLM fallback could not place. Fix on the Classification tab or add a tag_map rule.'
    FROM alloc, p WHERE month = p.as_of_month GROUP BY p.as_of_month, p.unalloc_thr
),
c9 AS (
    SELECT 9, 'Model-placed spend to review', strftime(p.as_of_month, '%Y-%m'),
           0.0, COALESCE(SUM(u.gpu_hours * r.alloc_rate) FILTER (WHERE u.needs_review AND u.bucket <> 'unallocated'), 0),
           COALESCE(SUM(u.gpu_hours * r.alloc_rate) FILTER (WHERE u.needs_review AND u.bucket <> 'unallocated'), 0), 'INFO',
           'LLM answers below the Jev threshold: accepted, but a person should confirm them. Jev placed $'
             || CAST(round(COALESCE(SUM(u.gpu_hours * r.alloc_rate) FILTER (WHERE u.method = 'jev'), 0)) AS BIGINT)
             || ', the LLM $' || CAST(round(COALESCE(SUM(u.gpu_hours * r.alloc_rate) FILTER (WHERE u.method = 'llm'), 0)) AS BIGINT) || '.'
    FROM usage_class u JOIN pool_rate r USING (month, provider, gpu_type), p WHERE u.month = p.as_of_month GROUP BY p.as_of_month
),
c10 AS (
    SELECT 10, 'Reserved capacity is used', provider || ' ' || gpu_type || ' ' || strftime(month, '%Y-%m'),
           (SELECT idle_thr FROM p), idle_hours / reserved_hours, idle_cost,
           CASE WHEN idle_hours / reserved_hours > (SELECT idle_thr FROM p) THEN 'INFO' ELSE 'PASS' END,
           CAST(round(idle_hours) AS BIGINT) || ' reserved GPU-hours unused (' || round(100 * idle_hours / reserved_hours, 1) || '%)'
    FROM pool_month, p WHERE month = p.as_of_month AND reserved_hours > 0
),
c11 AS (
    SELECT 11, 'Spend within budget', b.bucket || ' ' || strftime(b.month, '%Y-%m'),
           b.budget_usd, COALESCE(a.cost, 0), COALESCE(a.cost, 0) - b.budget_usd,
           CASE WHEN ABS(COALESCE(a.cost, 0) - b.budget_usd) <= (SELECT budget_tol FROM p) * b.budget_usd THEN 'PASS'
                WHEN COALESCE(a.cost, 0) > b.budget_usd THEN 'FLAG' ELSE 'INFO' END,
           CASE WHEN COALESCE(a.cost, 0) > b.budget_usd THEN 'Over' ELSE 'Under' END || ' budget by '
             || round(100 * ABS(COALESCE(a.cost, 0) / NULLIF(b.budget_usd, 0) - 1), 1) || '%'
    FROM (SELECT month, bucket, SUM(budget_usd) AS budget_usd FROM src_budget GROUP BY ALL) b
    LEFT JOIN (SELECT month, bucket, SUM(cost_usd) AS cost FROM alloc GROUP BY ALL) a USING (month, bucket), p
    WHERE b.month = p.as_of_month
),
c12 AS (
    SELECT 12, 'Runs within planned GPU-hours', run_id || COALESCE(' (' || NULLIF(customer, '') || ')', ''),
           planned_gpu_hours, actual_gpu_hours, (actual_gpu_hours - planned_gpu_hours) * cost_usd / NULLIF(actual_gpu_hours, 0),
           'FLAG', round(100 * (actual_gpu_hours / planned_gpu_hours - 1), 1) || '% over plan: ' || COALESCE(description, '')
    FROM runs_out, p WHERE planned_gpu_hours > 0 AND actual_gpu_hours > planned_gpu_hours * (1 + p.run_over)
),
c13 AS (
    SELECT 13, 'Contract renewals and notice deadlines', COALESCE(contract_id, provider || ' ' || gpu_type),
           CAST(notice_days AS DOUBLE), CAST(date_diff('day', p.as_of_end, end_date - CAST(COALESCE(notice_days, 0) AS INTEGER)) AS DOUBLE),
           committed_gpus * 24 * rate_per_gpu_hour * 30,
           CASE WHEN date_diff('day', p.as_of_end, end_date - CAST(COALESCE(notice_days, 0) AS INTEGER)) <= p.renewal_days THEN 'INFO' ELSE 'PASS' END,
           'Ends ' || strftime(end_date, '%Y-%m-%d') || '; notice due ' || strftime(end_date - CAST(COALESCE(notice_days, 0) AS INTEGER), '%Y-%m-%d')
             || CASE WHEN auto_renew THEN ' (auto-renews if no notice)' ELSE '' END
    FROM src_vendor_contracts, p WHERE end_date >= p.as_of_end
),
c14 AS (
    SELECT 14, 'Usage-billed revenue ties to booked revenue', b.customer || ' ' || strftime(p.as_of_month, '%Y-%m'),
           b.billed, COALESCE(r.booked, 0), COALESCE(r.booked, 0) - b.billed,
           CASE WHEN ABS(COALESCE(r.booked, 0) - b.billed) <= p.rev_tol * GREATEST(b.billed, 1) THEN 'PASS' ELSE 'FLAG' END,
           'Tokens x price list, less discount, vs revenue booked. '
             || CASE WHEN COALESCE(r.booked, 0) < b.billed THEN 'Booked is lower: usage not invoiced, or a price not in the system?'
                     ELSE 'Booked is higher: a minimum commit, a one-off fee, or usage missing from the export?' END
    FROM (SELECT customer, SUM(billed_usd) AS billed FROM billing, p WHERE month = p.as_of_month GROUP BY 1) b
    LEFT JOIN (SELECT customer, SUM(revenue_usd) AS booked FROM src_customer_revenue, p WHERE month = p.as_of_month GROUP BY 1) r USING (customer), p
    WHERE 'customer_revenue' IN (SELECT source FROM loaded)
),
c15 AS (
    SELECT 15, 'Every model used is on the price list', 'reporting window', 0.0, CAST(COUNT(*) AS DOUBLE), 0.0,
           CASE WHEN COUNT(*) = 0 THEN 'PASS' ELSE 'FLAG' END,
           CASE WHEN COUNT(*) = 0 THEN 'All usage priced'
                ELSE 'Not on the price list (billed at $0): ' || string_agg(DISTINCT model, ', ') END
    FROM billing, p WHERE unpriced AND month BETWEEN p.window_start AND p.as_of_month
),
c16 AS (
    SELECT 16, 'Resold third-party model tokens cover their cost', a.model || ' / ' || a.customer,
           a.cost, COALESCE(b.billed, 0), COALESCE(b.billed, 0) - a.cost,
           CASE WHEN COALESCE(b.billed, 0) >= a.cost THEN 'PASS' ELSE 'FLAG' END,
           'Billed to the customer vs charged by the vendor this month'
             || CASE WHEN COALESCE(b.disc, 0) > 0 THEN ' (customer discount ' || round(100 * b.disc) || '% applies to these tokens too)' ELSE '' END
    FROM (SELECT customer, model, SUM(cost_usd) AS cost FROM api_cost, p WHERE month = p.as_of_month GROUP BY ALL) a
    LEFT JOIN (SELECT customer, model, SUM(billed_usd) AS billed, MAX(discount_pct) AS disc FROM billing, p WHERE month = p.as_of_month GROUP BY ALL) b
      USING (customer, model)
),
c17 AS (
    SELECT 17, 'Models earn more than their GPU and third-party cost', m.model,
           m.cost, m.billed, m.billed - m.cost, CASE WHEN m.billed >= m.cost THEN 'PASS' ELSE 'INFO' END,
           'Billed $' || CAST(round(m.billed) AS BIGINT) || ' vs GPU $' || CAST(round(m.gpu) AS BIGINT)
             || ' + third-party $' || CAST(round(m.api) AS BIGINT) || ' this month (before idle and platform overhead)'
    FROM (SELECT model, SUM(billed) AS billed, SUM(gpu) AS gpu, SUM(api) AS api, SUM(gpu) + SUM(api) AS cost FROM (
              SELECT model, billed_usd AS billed, 0 AS gpu, 0 AS api FROM billing, p WHERE month = p.as_of_month AND model <> ''
              UNION ALL SELECT model, 0, cost_usd, 0 FROM alloc, p WHERE month = p.as_of_month AND model <> ''
                    AND bucket IN ('customer_post_training', 'customer_inference', 'customer_evals')
              UNION ALL SELECT model, 0, 0, cost_usd FROM api_cost, p WHERE month = p.as_of_month)
          GROUP BY 1 HAVING SUM(billed) > 0 OR SUM(gpu) > 0) m
),
skips AS (
    SELECT n, name, 'source not connected', NULL::DOUBLE, NULL::DOUBLE, 0.0, 'SKIP', 'Connect ' || src || ' to run this check'
    FROM (VALUES (6, 'Invoice rates match the contract / rate card', 'vendor_contracts'),
                 (10, 'Reserved capacity is used', 'vendor_contracts'),
                 (11, 'Spend within budget', 'budget'),
                 (12, 'Runs within planned GPU-hours', 'run_registry'),
                 (13, 'Contract renewals and notice deadlines', 'vendor_contracts'),
                 (14, 'Usage-billed revenue ties to booked revenue', 'token_usage'),
                 (15, 'Every model used is on the price list', 'token_usage'),
                 (16, 'Resold third-party model tokens cover their cost', 'api_spend'),
                 (17, 'Models earn more than their GPU and third-party cost', 'token_usage')) t(n, name, src)
    WHERE src NOT IN (SELECT source FROM loaded)
)
SELECT * FROM c1 UNION ALL SELECT * FROM c2 UNION ALL SELECT * FROM c3 UNION ALL SELECT * FROM c4
UNION ALL SELECT * FROM c5 UNION ALL SELECT * FROM c6 UNION ALL SELECT * FROM c7 UNION ALL SELECT * FROM c8
UNION ALL SELECT * FROM c9 UNION ALL SELECT * FROM c10 UNION ALL SELECT * FROM c11 UNION ALL SELECT * FROM c12
UNION ALL SELECT * FROM c13 UNION ALL SELECT * FROM c14 UNION ALL SELECT * FROM c15 UNION ALL SELECT * FROM c16
UNION ALL SELECT * FROM c17 UNION ALL SELECT * FROM skips;
