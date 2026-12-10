# Phase 6C reference data and production preparation

Use only the authorized target project schema. Existing local migrations 0001–0006 must not be rerun blindly. Verify columns/tables first. Apply missing migrations through the instructor, not application startup.

Local-only source import (both schemas exist locally):

```sql
INSERT INTO medicine_catalog (medicine_id, medicine_name)
SELECT MED_ID, TRIM(MED_NAME) FROM healthcare.stg_medicine
WHERE MED_NAME IS NOT NULL AND TRIM(MED_NAME) <> '';
```

For RDS, export medicine_catalog (ID/name only) from local and have the instructor import into the approved project schema. Do not assume healthcare exists on RDS. Expected 346302 matching IDs based on local validation. Check matching counts using 0005 verify script. No clinical patient data is needed for this import.

Allergy seed (run against target schema, after allergy creation; verify excluded names):

```sql
INSERT INTO allergy(name)
SELECT DISTINCT TRIM(d.allergy_name) FROM dim_allergy d
WHERE d.allergy_name IS NOT NULL AND TRIM(d.allergy_name) <> ''
AND CHAR_LENGTH(TRIM(d.allergy_name)) <= 100
AND NOT EXISTS (SELECT 1 FROM allergy a WHERE a.name=TRIM(d.allergy_name));
```

Expected local allergy count: 44. Verify target counts independently. App account needs SELECT on medicine_catalog, dim_medicine, dim_unit_of_measure, patient_prescription and existing clinical grants. Existing production approval gate remains. No runtime cross-schema access. No automatic migrations. Prescription entry is disabled if catalog or medicine_id column unavailable; historical prescription rows remain readable when the column is absent. Existing historical patients remain read-only.
