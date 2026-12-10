# Rollup refresh with distinct patient metrics (NOT APPROVED for production)

## What it writes
- `refresh()` deletes ALL rows of `kc_dashboard_rollup` and reinserts them in one transaction.
- Source tables are only read. The table definition does not change.
- New metrics: `gender_patients`, `age_patients`: distinct patients per month,
  per department, plus an all-departments row with `department_id = -999999`.
  (-1 is not used because an Unknown department member can have that key.)
- Existing load SQL is unchanged.

## Preserving existing metrics
Existing values are recomputed from the warehouse as it is NOW. If the warehouse
changed since the last refresh (for example the inventory sample), they will change.
Before running:
1. Export the current table (read-only), e.g. `mysqldump --single-transaction --set-gtid-purged=OFF
   -h HOST -u USER -p 2026_3dsa_6_kchospital kc_dashboard_rollup > rollup_backup.sql`
2. Record per-metric totals:
   `SELECT metric, COUNT(*), SUM(quantity) FROM kc_dashboard_rollup GROUP BY metric;`
3. After the refresh, run it again and compare. Restoring the dump replaces the
   table and needs its own approval.

A failed load or validation rolls back. An empty new metric also aborts the whole refresh.

## Disposable MySQL 8 test (synthetic fixture, 2026-12-10)
- Old script: 16 rows. New script: 22 rows. Lost or changed old rows: 0.
- Added rows: only the two new metrics.
- One patient with two visits counted once.
- Forced failure: previous 22 rows stayed.

Not tested: real data volume, run time, RDS grants.
