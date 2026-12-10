CREATE TABLE IF NOT EXISTS patient_prescription (
  id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
  patient_id INT UNSIGNED NOT NULL,
  medicine_name VARCHAR(255) NOT NULL,
  medicine_type VARCHAR(50) NOT NULL,
  dosage VARCHAR(100) NOT NULL,
  frequency VARCHAR(100) NOT NULL,
  prescribed_date DATE NOT NULL,
  created_at TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  CONSTRAINT chk_prescription_not_blank CHECK (
    TRIM(medicine_name) <> '' AND TRIM(medicine_type) <> ''
    AND TRIM(dosage) <> '' AND TRIM(frequency) <> ''
  ),
  CONSTRAINT fk_prescription_patient FOREIGN KEY (patient_id) REFERENCES patient(id),
  INDEX idx_prescription_patient_date (patient_id, prescribed_date)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;