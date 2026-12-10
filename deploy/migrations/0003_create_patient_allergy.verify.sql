SELECT
  EXISTS (
    SELECT 1 FROM information_schema.tables
    WHERE table_schema = DATABASE() AND table_name = 'patient_allergy'
      AND engine = 'InnoDB'
  )
  AND 4 = (
    SELECT COUNT(*) FROM information_schema.columns
    WHERE table_schema = DATABASE() AND table_name = 'patient_allergy' AND (
      (column_name IN ('patient_id', 'allergy_id') AND column_type = 'int unsigned' AND is_nullable = 'NO')
      OR (column_name = 'severity' AND column_type = 'varchar(50)' AND is_nullable = 'YES')
      OR (column_name = 'reaction' AND column_type = 'varchar(100)' AND is_nullable = 'YES')
    )
  )
  AND 2 = (
    SELECT COUNT(*) FROM information_schema.key_column_usage
    WHERE table_schema = DATABASE() AND table_name = 'patient_allergy'
      AND constraint_name = 'PRIMARY' AND (
        (column_name = 'patient_id' AND ordinal_position = 1)
        OR (column_name = 'allergy_id' AND ordinal_position = 2)
      )
  )
  AND 2 = (
    SELECT COUNT(*) FROM information_schema.key_column_usage
    WHERE table_schema = DATABASE() AND table_name = 'patient_allergy'
      AND referenced_table_schema = DATABASE() AND referenced_column_name = 'id' AND (
        (column_name = 'patient_id' AND referenced_table_name = 'patient')
        OR (column_name = 'allergy_id' AND referenced_table_name = 'allergy')
      )
  );
