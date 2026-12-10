-- Additive migration: add blood_type column to patient table.
ALTER TABLE patient
  ADD COLUMN IF NOT EXISTS blood_type ENUM('A+','A-','B+','B-','AB+','AB-','O+','O-','Unknown')
  NOT NULL DEFAULT 'Unknown' AFTER sex;
