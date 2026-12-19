-- Ten most expensive assets in one reporting month.
SELECT
    asset_id,
    resource_name,
    resource_type,
    cloud_provider,
    region,
    environment,
    application_name,
    cost_center,
    usage_quantity,
    usage_unit,
    unit_price,
    total_cost
FROM cost_analytics.asset_costs
WHERE year = '2026'
  AND month = '12'
ORDER BY total_cost DESC
LIMIT 10;
