-- Month-over-month cost comparison using window functions.
--
-- LAG reaches back one row in the (year, month) ordering, so the first month of
-- the window has no comparison basis and reports NULL deltas rather than a
-- misleading 100% increase.
WITH monthly AS (
    SELECT
        year,
        month,
        SUM(total_cost) AS monthly_cost,
        COUNT(*)        AS record_count
    FROM cost_analytics.asset_costs
    WHERE year = '2026'
    GROUP BY year, month
)
SELECT
    year,
    month,
    record_count,
    monthly_cost,
    LAG(monthly_cost) OVER (ORDER BY year, month) AS previous_month_cost,
    monthly_cost - LAG(monthly_cost) OVER (ORDER BY year, month) AS cost_change,
    CASE
        WHEN LAG(monthly_cost) OVER (ORDER BY year, month) IS NULL THEN NULL
        WHEN LAG(monthly_cost) OVER (ORDER BY year, month) = 0 THEN NULL
        ELSE ROUND(
            100.0 * (monthly_cost - LAG(monthly_cost) OVER (ORDER BY year, month))
                  / LAG(monthly_cost) OVER (ORDER BY year, month),
            2
        )
    END AS cost_change_pct
FROM monthly
ORDER BY year, month;
