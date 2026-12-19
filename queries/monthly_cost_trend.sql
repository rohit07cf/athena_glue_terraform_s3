-- Monthly cost trend across one reporting year.
--
-- Twelve populated months in a clean dataset return twelve rows totalling
-- 12,000 records.
SELECT
    year,
    month,
    COUNT(*)        AS record_count,
    SUM(total_cost) AS monthly_cost
FROM cost_analytics.asset_costs
WHERE year = '2026'
GROUP BY year, month
ORDER BY year, month;
