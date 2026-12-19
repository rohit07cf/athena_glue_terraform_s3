-- Monthly cost and record count for one reporting period.
--
-- record_count must be exactly 1,000 for a month ingested with the default
-- settings, and must stay at 1,000 after the month is re-processed.
SELECT
    year,
    month,
    COUNT(*)                      AS record_count,
    COUNT(DISTINCT asset_id)      AS distinct_assets,
    SUM(total_cost)               AS monthly_cost,
    ROUND(AVG(total_cost), 2)     AS average_asset_cost,
    MAX(total_cost)               AS most_expensive_asset_cost,
    MAX(currency)                 AS currency
FROM cost_analytics.asset_costs
WHERE year = '2026'
  AND month = '12'
GROUP BY year, month;
