-- Apply only if column/index not already present.
ALTER TABLE patient_prescription ADD COLUMN medicine_id VARCHAR(20) NULL AFTER patient_id;
CREATE INDEX idx_prescription_medicine_id ON patient_prescription (medicine_id);
