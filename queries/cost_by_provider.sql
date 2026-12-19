-- Cost split by cloud provider for one reporting month.
SELECT
    cloud_provider,
    COUNT(*)                                                     AS asset_count,
    SUM(total_cost)                                              AS total_cost,
    ROUND(100.0 * SUM(total_cost) / SUM(SUM(total_cost)) OVER (), 2) AS pct_of_month
FROM cost_analytics.asset_costs
WHERE year = '2026'
  AND month = '12'
GROUP BY cloud_provider
ORDER BY total_cost DESC;
