-- 45_billing.sql
-- The revenue side: what each customer's usage bills at the price list, less their discount, and what
-- the third-party models resold to them cost. Prices are $ per million tokens.
-- Sandbox and trace-storage rates come from config (pricing:), defaulting to the public page.

CREATE OR REPLACE TABLE prices AS
SELECT slug, COALESCE(model_name, slug) AS model_name, COALESCE(kind, '') AS kind,
       COALESCE(prefill, 0) AS prefill, COALESCE(cached_prefill, 0) AS cached_prefill,
       COALESCE(cache_write, 0) AS cache_write, COALESCE(sample, 0) AS sample, COALESCE(train, 0) AS train
FROM src_price_list WHERE slug IS NOT NULL;

CREATE OR REPLACE TABLE billing AS
WITH t AS (
    SELECT u.month, u.customer, COALESCE(u.model, '') AS model, u.product,
           COALESCE(SUM(prefill_tokens), 0) AS prefill_tokens, COALESCE(SUM(cached_prefill_tokens), 0) AS cached_prefill_tokens,
           COALESCE(SUM(cache_write_tokens), 0) AS cache_write_tokens, COALESCE(SUM(sample_tokens), 0) AS sample_tokens,
           COALESCE(SUM(train_tokens), 0) AS train_tokens, COALESCE(SUM(cpu_hours), 0) AS cpu_hours,
           COALESCE(SUM(gib_hours), 0) AS gib_hours, COALESCE(SUM(storage_gb), 0) AS storage_gb
    FROM src_token_usage u WHERE u.month IS NOT NULL AND u.customer IS NOT NULL GROUP BY ALL)
SELECT t.*,
       CASE WHEN t.product = 'sandbox' THEN t.cpu_hours * pp.cpu_hour + t.gib_hours * pp.gib_hour
            WHEN t.product = 'storage' THEN GREATEST(t.storage_gb - pp.storage_free_gb, 0) * pp.storage_gb_month
            ELSE (t.prefill_tokens * p.prefill + t.cached_prefill_tokens * p.cached_prefill + t.cache_write_tokens * p.cache_write
                  + t.sample_tokens * p.sample + CASE WHEN t.product = 'train' THEN t.train_tokens * p.train ELSE 0 END) / 1e6
       END AS list_usd,
       COALESCE(c.discount_pct, 0) AS discount_pct,
       (t.product NOT IN ('sandbox', 'storage') AND p.slug IS NULL) AS unpriced
FROM t LEFT JOIN prices p ON p.slug = t.model
LEFT JOIN (SELECT customer, MAX(discount_pct) AS discount_pct FROM src_customers GROUP BY 1) c USING (customer), pricing_params pp;

ALTER TABLE billing ADD COLUMN billed_usd DOUBLE;
UPDATE billing SET billed_usd = COALESCE(list_usd, 0) * (1 - discount_pct);

-- Third-party model cost per customer: as given, or split by each customer's billed share of that model.
CREATE OR REPLACE TABLE api_cost AS
WITH given AS (SELECT month, customer, model, SUM(amount_usd) AS cost_usd FROM src_api_spend WHERE customer IS NOT NULL GROUP BY ALL),
pooled AS (SELECT month, model, SUM(amount_usd) AS cost_usd FROM src_api_spend WHERE customer IS NULL GROUP BY ALL),
share AS (SELECT month, model, customer, list_usd / NULLIF(SUM(list_usd) OVER (PARTITION BY month, model), 0) AS w FROM billing)
SELECT * FROM given
UNION ALL
SELECT p.month, s.customer, p.model, p.cost_usd * s.w FROM pooled p JOIN share s USING (month, model) WHERE s.w IS NOT NULL;

CREATE OR REPLACE TABLE billing_out AS
SELECT b.month, b.customer, b.model, b.product, b.prefill_tokens, b.cached_prefill_tokens, b.cache_write_tokens, b.sample_tokens,
       b.train_tokens, b.cpu_hours, b.gib_hours, b.storage_gb, b.list_usd, b.discount_pct, b.billed_usd
FROM billing b, p WHERE b.month BETWEEN p.window_start AND p.as_of_month ORDER BY 1, 2, 3, 4;

CREATE OR REPLACE TABLE api_cost_out AS
SELECT a.month, a.customer, a.model, SUM(a.cost_usd) AS cost_usd FROM api_cost a, p
WHERE a.month BETWEEN p.window_start AND p.as_of_month GROUP BY ALL ORDER BY 1, 2, 3;

-- Models with any activity in the window, biggest billed first (the Models tab's row list).
CREATE OR REPLACE TABLE model_list AS
SELECT model, SUM(billed) AS billed FROM (
    SELECT model, billed_usd AS billed FROM billing_out WHERE model <> ''
    UNION ALL SELECT model, 0 FROM alloc_window WHERE model <> '' AND bucket IN ('customer_post_training', 'customer_inference', 'customer_evals'))
GROUP BY 1 ORDER BY 2 DESC, 1;
