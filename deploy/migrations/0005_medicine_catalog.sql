-- Apply only if not already present; use target project schema.
CREATE TABLE medicine_catalog (
 medicine_id VARCHAR(20) PRIMARY KEY,
 medicine_name VARCHAR(255) NOT NULL,
 INDEX idx_medicine_name (medicine_name)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci;
