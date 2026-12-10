CREATE TABLE patient_allergy (
    patient_id INT UNSIGNED NOT NULL,
    allergy_id INT UNSIGNED NOT NULL,
    severity VARCHAR(50),
    reaction VARCHAR(100),

    PRIMARY KEY (patient_id, allergy_id),

    FOREIGN KEY (patient_id)
        REFERENCES patient(id),

    FOREIGN KEY (allergy_id)
        REFERENCES allergy(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4;
