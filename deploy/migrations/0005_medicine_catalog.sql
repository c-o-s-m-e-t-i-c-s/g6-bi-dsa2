CREATE TABLE medicine_catalog (
  medicine_id VARCHAR(20) COLLATE utf8mb4_0900_ai_ci PRIMARY KEY,
  medicine_name VARCHAR(255) NOT NULL,
  INDEX idx_medicine_name (medicine_name)
);
