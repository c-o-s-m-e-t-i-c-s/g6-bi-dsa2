# 0002 allergy rollout (NOT APPROVED)

1. Back up the schema.
2. Run `0002_patient_allergy.sql` once as the schema operator.
3. Grant the runtime account (replace user and host with the real ones):

```sql
GRANT SELECT, INSERT ON `2026_3dsa_6_kchospital`.`allergy` TO 'runtime_user'@'host';
GRANT SELECT, INSERT ON `2026_3dsa_6_kchospital`.`patient_allergy` TO 'runtime_user'@'host';
```

No UPDATE, DELETE or DDL. The form enables itself once SELECT works.
Allergies can be entered at registration only.
Do not add these tables to `PROJECTIONS` before step 3, or `/health/` fails.
