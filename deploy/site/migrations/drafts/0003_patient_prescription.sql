-- Draft for administrator review.
CREATE TABLE patient_prescription (
 id INT UNSIGNED NOT NULL AUTO_INCREMENT PRIMARY KEY,
 patient_id INT UNSIGNED NOT NULL,
 medicine VARCHAR(100) NOT NULL,
 dosage VARCHAR(100) NOT NULL,
 frequency VARCHAR(100) NOT NULL,
 prescribed_on DATE NOT NULL,
 FOREIGN KEY (patient_id) REFERENCES patient(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
