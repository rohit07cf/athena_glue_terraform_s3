-- Dataset quality gate for one reporting month.
--
-- Returns one row per check with a PASS/FAIL verdict, so the whole gate is a
-- single Athena statement that a deployment script can assert on. Every check
-- must report PASS for a healthy month.
WITH source AS (
    SELECT *
    FROM cost_analytics.asset_costs
    WHERE year = '2026'
      AND month = '12'
),
metrics AS (
    SELECT
        COUNT(*)                                                       AS record_count,
        COUNT(DISTINCT asset_id)                                       AS distinct_assets,
        COUNT(DISTINCT record_id)                                      AS distinct_records,
        COUNT_IF(
            compute_cost + storage_cost + network_cost + other_cost <> total_cost
        )                                                              AS total_cost_mismatches,
        COUNT_IF(cpu_utilization_pct < 0 OR cpu_utilization_pct > 100) AS cpu_out_of_range,
        COUNT_IF(
            memory_utilization_pct < 0 OR memory_utilization_pct > 100
        )                                                              AS memory_out_of_range,
        COUNT_IF(total_cost < 0)                                       AS negative_costs,
        COUNT_IF(currency <> 'USD')                                    AS unexpected_currency,
        COUNT(DISTINCT currency)                                       AS distinct_currencies
    FROM source
)
SELECT check_name, actual_value, expectation, verdict
FROM (
    SELECT 'record_count_is_1000'      AS check_name,
           CAST(record_count AS VARCHAR) AS actual_value,
           '= 1000'                    AS expectation,
           IF(record_count = 1000, 'PASS', 'FAIL') AS verdict,
           1 AS sort_order
    FROM metrics
    UNION ALL
    SELECT 'no_duplicate_assets',
           CAST(record_count - distinct_assets AS VARCHAR),
           'duplicate asset_id count = 0',
           IF(record_count = distinct_assets, 'PASS', 'FAIL'),
           2
    FROM metrics
    UNION ALL
    SELECT 'no_duplicate_record_ids',
           CAST(record_count - distinct_records AS VARCHAR),
           'duplicate record_id count = 0',
           IF(record_count = distinct_records, 'PASS', 'FAIL'),
           3
    FROM metrics
    UNION ALL
    SELECT 'total_cost_equals_components',
           CAST(total_cost_mismatches AS VARCHAR),
           'mismatching rows = 0',
           IF(total_cost_mismatches = 0, 'PASS', 'FAIL'),
           4
    FROM metrics
    UNION ALL
    SELECT 'cpu_utilization_within_bounds',
           CAST(cpu_out_of_range AS VARCHAR),
           'rows outside 0-100 = 0',
           IF(cpu_out_of_range = 0, 'PASS', 'FAIL'),
           5
    FROM metrics
    UNION ALL
    SELECT 'memory_utilization_within_bounds',
           CAST(memory_out_of_range AS VARCHAR),
           'rows outside 0-100 = 0',
           IF(memory_out_of_range = 0, 'PASS', 'FAIL'),
           6
    FROM metrics
    UNION ALL
    SELECT 'no_negative_costs',
           CAST(negative_costs AS VARCHAR),
           'rows with total_cost < 0 = 0',
           IF(negative_costs = 0, 'PASS', 'FAIL'),
           7
    FROM metrics
    UNION ALL
    SELECT 'single_expected_currency',
           CAST(distinct_currencies AS VARCHAR),
           'distinct currencies = 1 and all USD',
           IF(distinct_currencies = 1 AND unexpected_currency = 0, 'PASS', 'FAIL'),
           8
    FROM metrics
) AS checks
ORDER BY sort_order;
