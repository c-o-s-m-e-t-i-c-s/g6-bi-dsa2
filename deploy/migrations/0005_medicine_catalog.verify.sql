SHOW CREATE TABLE medicine_catalog;
SELECT COUNT(*) total_medicines, COUNT(c.medicine_id) matched_medicines
FROM dim_medicine m LEFT JOIN medicine_catalog c ON c.medicine_id=m.medicine_id;
