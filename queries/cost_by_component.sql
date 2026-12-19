-- Monthly costs broken down by compute, storage, network and other cost.
--
-- The four components re-sum to total_cost by construction; the final column
-- re-checks that invariant in the warehouse rather than trusting the writer.
SELECT
    year,
    month,
    SUM(compute_cost) AS compute_cost,
    SUM(storage_cost) AS storage_cost,
    SUM(network_cost) AS network_cost,
    SUM(other_cost)   AS other_cost,
    SUM(total_cost)   AS total_cost,
    SUM(compute_cost) + SUM(storage_cost) + SUM(network_cost) + SUM(other_cost)
        - SUM(total_cost) AS reconciliation_difference
FROM cost_analytics.asset_costs
WHERE year = '2026'
GROUP BY year, month
ORDER BY year, month;
