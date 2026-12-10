ALTER TABLE patient_prescription
  DROP CHECK chk_prescription_not_blank,
  RENAME COLUMN medicine_name TO medicine,
  RENAME COLUMN prescribed_date TO prescribed_on,
  MODIFY COLUMN medicine_type VARCHAR(50) NULL,
  ADD CONSTRAINT chk_prescription_fields_not_blank CHECK (
    TRIM(medicine) <> ''
    AND (medicine_type IS NULL OR TRIM(medicine_type) <> '')
    AND TRIM(dosage) <> ''
    AND TRIM(frequency) <> ''
  );
