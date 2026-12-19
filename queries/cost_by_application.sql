-- Application-level cost aggregation for one reporting month.
SELECT
    application_id,
    application_name,
    business_unit,
    COUNT(*)                  AS asset_count,
    SUM(total_cost)           AS application_cost,
    SUM(compute_cost)         AS compute_cost,
    SUM(storage_cost)         AS storage_cost,
    SUM(network_cost)         AS network_cost,
    SUM(other_cost)           AS other_cost
FROM cost_analytics.asset_costs
WHERE year = '2026'
  AND month = '12'
GROUP BY application_id, application_name, business_unit
ORDER BY application_cost DESC;
