SELECT
  EXISTS (
    SELECT 1 FROM information_schema.tables
    WHERE table_schema = DATABASE() AND table_name = 'allergy'
      AND engine = 'InnoDB'
  )
  AND EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = DATABASE() AND table_name = 'allergy'
      AND column_name = 'id' AND column_type = 'int unsigned'
      AND is_nullable = 'NO' AND extra = 'auto_increment'
  )
  AND EXISTS (
    SELECT 1 FROM information_schema.columns
    WHERE table_schema = DATABASE() AND table_name = 'allergy'
      AND column_name = 'name' AND column_type = 'varchar(100)'
      AND is_nullable = 'NO'
  )
  AND EXISTS (
    SELECT 1 FROM information_schema.statistics
    WHERE table_schema = DATABASE() AND table_name = 'allergy'
      AND index_name = 'PRIMARY'
    GROUP BY index_name
    HAVING COUNT(*) = 1 AND MAX(column_name = 'id') = 1
  )
  AND EXISTS (
    SELECT 1 FROM information_schema.statistics
    WHERE table_schema = DATABASE() AND table_name = 'allergy'
      AND non_unique = 0
    GROUP BY index_name
    HAVING COUNT(*) = 1 AND MAX(column_name = 'name') = 1
  );
