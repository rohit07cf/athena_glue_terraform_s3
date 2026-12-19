-- Retrieve monthly asset data.
--
-- Partition filters on `year` and `month` are given as explicit string
-- literals: the partition keys are typed `string` so that Athena partition
-- projection can zero-pad the month, and projection prunes everything outside
-- the predicate before a single byte of S3 is read.
SELECT *
FROM cost_analytics.asset_costs
WHERE year = '2026'
  AND month = '12'
LIMIT 100;
