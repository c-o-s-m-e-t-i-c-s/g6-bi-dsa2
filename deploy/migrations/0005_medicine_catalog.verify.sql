SELECT EXISTS (SELECT 1 FROM information_schema.statistics WHERE table_schema = DATABASE() AND table_name = 'medicine_catalog' AND index_name = 'idx_medicine_name');
