# Phase 6C reference data and production preparation

Use only the authorized target project schema. Keep applied migrations intact. The reviewed deployment runner applies migrations 0005–0007 to create the catalog, add the optional medicine ID, and index it.

Local-only source import (both schemas exist locally):

```sql
INSERT INTO medicine_catalog (medicine_id, medicine_name)
SELECT MED_ID, TRIM(MED_NAME) FROM healthcare.stg_medicine
WHERE MED_NAME IS NOT NULL AND TRIM(MED_NAME) <> '';
```

For RDS, export medicine_catalog (ID/name only) from local and have the instructor import into the approved project schema. Do not assume healthcare exists on RDS. Expected 346302 matching IDs based on local validation. Check that the imported IDs match dim_medicine separately from migration verification. No clinical patient data is needed for this import.

Allergy seed (run against target schema, after allergy creation; verify excluded names):

```sql
INSERT INTO allergy(name)
SELECT DISTINCT TRIM(d.allergy_name) FROM dim_allergy d
WHERE d.allergy_name IS NOT NULL AND TRIM(d.allergy_name) <> ''
AND CHAR_LENGTH(TRIM(d.allergy_name)) <= 100
AND NOT EXISTS (SELECT 1 FROM allergy a WHERE a.name=TRIM(d.allergy_name));
```

Expected local allergy count: 44. Verify target counts independently. App account needs SELECT on medicine_catalog, dim_medicine, dim_unit_of_measure, patient_prescription and existing clinical grants. Existing production approval gate remains. No runtime cross-schema access. The existing prescription form remains available while the catalog is empty or unavailable. Existing historical patients remain read-only.
