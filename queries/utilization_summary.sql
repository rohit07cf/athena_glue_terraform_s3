-- Average asset utilisation by resource type for one reporting month.
--
-- Storage and network assets report NULL utilisation because the metric does
-- not apply to them. AVG ignores NULLs, so reporting the count of rows that
-- actually carry a measurement keeps the averages honest.
SELECT
    resource_type,
    environment,
    COUNT(*)                                  AS asset_count,
    COUNT(cpu_utilization_pct)                AS assets_reporting_cpu,
    ROUND(AVG(cpu_utilization_pct), 2)        AS avg_cpu_utilization_pct,
    ROUND(AVG(memory_utilization_pct), 2)     AS avg_memory_utilization_pct,
    ROUND(APPROX_PERCENTILE(cpu_utilization_pct, 0.95), 2) AS p95_cpu_utilization_pct,
    SUM(total_cost)                           AS total_cost
FROM cost_analytics.asset_costs
WHERE year = '2026'
  AND month = '12'
GROUP BY resource_type, environment
ORDER BY resource_type, environment;
