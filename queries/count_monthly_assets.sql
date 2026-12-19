-- Count the assets reported in one month.
SELECT COUNT(*) AS record_count
FROM cost_analytics.asset_costs
WHERE year = '2026'
  AND month = '12';
