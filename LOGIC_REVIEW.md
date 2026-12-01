# Logic review: what to confirm before trusting the numbers

Every rule below is a choice. They are reasonable defaults for a lab that reserves GPUs and bursts
on demand, but each one should be checked against the actual contracts and accounting policy.

## Cost

1. **Reserved hours are paid whether used or not.** Reserved hours = committed GPUs x 24 x days active.
   If a contract bills a monthly minimum spend instead of reserved GPUs, convert it to an equivalent
   GPU count, or add a `min_monthly_usd` rule.
2. **Usage is netted against the reservation per month, per provider and GPU type.** Some providers
   net per hour or per day; with hourly netting, a spiky month costs more than this model says.
3. **Hours above the reservation** are priced at the contract's `overage_rate`, else the `rate_card`.
   If neither exists, Check 3 flags it and those hours are costed at $0 until fixed.
4. **Two contracts on one pool** (e.g. a base reservation plus an expansion at a different rate) are
   summed; reserved invoice lines are matched to the contract with the same reserved hours.
5. **Non-GPU charges** (storage, network, support) are reported (Check 7) but kept out of GPU cost.
6. **Credits** on invoice lines reduce the invoiced amount; they are not spread over months.

## Allocation

7. **A job costs its GPU-hours x the pool's rate for used hours** (reserved rate, blended with
   overage when usage ran above the reservation). Idle reserved cost is its own bucket, never hidden
   inside the jobs that ran.
8. **Idle is booked to R&D by default** (`accounting.idle_treatment`). If capacity is reserved mainly
   to serve customers, COGS may be the better home; it changes gross margin.
9. **COGS vs R&D comes from the bucket**: customer post-training, inference and evals are cost of
   revenue; research, internal evals and platform work are R&D. Confirm with the auditors that
   customer-specific post-training belongs in COGS rather than capitalised or R&D.

## Classification

10. **Order: registry -> tag_map -> cached answer -> Jev -> LLM -> unallocated.** A rule or registry
    match always beats a model.
11. **Jev threshold (default 80%).** For customer buckets the threshold applies to the lower of the
    bucket and customer probabilities, so a job is never billed to a customer on a guess.
12. **The LLM only sees jobs Jev was unsure about**, and its answer is accepted at 60%+ confidence.
    Below the review threshold it is marked "Review?" and Check 9 totals it.
13. **If Jev returns no probability**, the answer is treated as below threshold (sent to the LLM).
14. **Cached answers** (`outputs/classification_cache.csv`) are reused for identical tag sets in later
    closes. Delete the file to re-ask.
15. **Simulated mode** is for the synthetic example only. Every simulated answer says "simulated" in its
    reason, and the Classification tab header shows the mode.

## Customers

16. **Overhead loading** spreads idle + platform cost over all non-overhead spend by usage share, then
    applies the Overrides percentage. Research spend absorbs its share, so customers are not charged
    for research capacity.

## Revenue and pricing

17. **Usage is priced at the list price less one discount per customer.** Contracted prices that differ by
    model or product need a per-customer price list; the discount applies to every product, including resold
    third-party tokens (the example shows how that can sell grader tokens below cost).
18. **Train tokens are charged only on the train product**; eval and deploy use the same model's other rates.
19. **Long-context rates are not applied.** Requests above a model's long-context threshold (200K / 272K tokens)
    are billed entirely at higher rates; that needs request-level data, not monthly totals. Billed revenue is
    therefore a floor for evaluation models used with very long prompts.
20. **Trace storage's free 10 GB is applied per customer per month**, and sandbox time at the CPU and GiB rates.
21. **Third-party model cost is cost of revenue** (pass-through). If the vendor invoice has no customer column,
    it is split by each customer's billed share of that model.
22. **Booked vs billed (Check 14)** tolerates 2%. Differences are expected for minimum commits, prepaid credits
    and one-off fees; the check says which direction the gap runs.

## Forecast

23. **All GPU types are pooled** in the forecast. The share of demand bought above the reservation this
    month is held constant (burst, wrong GPU type, fragmentation), then any demand beyond reserved
    capacity is added at the overflow rate.
24. **Renewals**: with `renew_expiring = 1`, contracts active at month end are assumed to continue at the
    same terms. Set 0 to see the cost if they lapse.

## Limits

- Not a general ledger: it produces the numbers and the checks, then a person books the entries.
- Synthetic example data: every provider, customer, person and number in `examples/` is made up. The price list in `reference/` is the public one.
