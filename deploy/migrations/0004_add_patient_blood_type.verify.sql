-- Read-only column contract; selected schema is asserted by the runner.
SELECT id,blood_type FROM patient WHERE 1=0;