-- Additive migration: add blood_type column to patient table safely in MySQL 8.0.
SET @col_exists := (
  SELECT COUNT(*)
  FROM information_schema.columns
  WHERE table_schema = DATABASE()
    AND table_name = 'patient'
    AND column_name = 'blood_type'
);

SET @ddl := IF(
  @col_exists = 0,
  "ALTER TABLE patient ADD COLUMN blood_type ENUM('A+','A-','B+','B-','AB+','AB-','O+','O-','Unknown') NOT NULL DEFAULT 'Unknown' AFTER sex",
  "SELECT 1"
);

PREPARE stmt FROM @ddl;
EXECUTE stmt;
DEALLOCATE PREPARE stmt;