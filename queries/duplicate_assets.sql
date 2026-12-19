-- Duplicate asset detection for one reporting month.
--
-- The data grain is one record per asset per month, so a healthy month returns
-- zero rows.
SELECT
    asset_id,
    COUNT(*)                   AS record_count,
    COUNT(DISTINCT record_id)  AS distinct_record_ids,
    SUM(total_cost)            AS summed_cost
FROM cost_analytics.asset_costs
WHERE year = '2026'
  AND month = '12'
GROUP BY asset_id
HAVING COUNT(*) > 1
ORDER BY record_count DESC, asset_id;
