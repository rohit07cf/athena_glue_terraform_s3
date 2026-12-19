-- Total cost calculation validation for one reporting month.
--
-- Returns the rows where total_cost disagrees with the sum of its components.
-- A healthy month returns zero rows.
SELECT
    record_id,
    asset_id,
    compute_cost,
    storage_cost,
    network_cost,
    other_cost,
    total_cost,
    compute_cost + storage_cost + network_cost + other_cost AS computed_total,
    total_cost - (compute_cost + storage_cost + network_cost + other_cost) AS difference
FROM cost_analytics.asset_costs
WHERE year = '2026'
  AND month = '12'
  AND total_cost <> compute_cost + storage_cost + network_cost + other_cost
ORDER BY ABS(total_cost - (compute_cost + storage_cost + network_cost + other_cost)) DESC
LIMIT 100;
