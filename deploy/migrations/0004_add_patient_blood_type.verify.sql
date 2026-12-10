SELECT EXISTS (SELECT 1 FROM information_schema.columns WHERE table_schema = DATABASE() AND table_name = 'patient' AND column_name = 'blood_type' AND data_type = 'enum' AND is_nullable = 'NO');
