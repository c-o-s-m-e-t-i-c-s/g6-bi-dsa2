"""Refresh KC Hospital's aggregate report from the imported MySQL warehouse.

Run as a database operator after a warehouse import. The application only needs
SELECT on kc_dashboard_rollup. No source table is changed.
"""

import argparse
import json
import sys

import pymysql

SCHEMA = '2026_3dsa_6_kchospital'
TABLE = 'kc_dashboard_rollup'
STAGE = 'kc_dashboard_rollup_stage'
DDL = f"""
    CREATE TABLE IF NOT EXISTS {TABLE} (
        metric VARCHAR(20) NOT NULL,
        period INT NOT NULL,
        department_id INT NOT NULL DEFAULT 0,
        label VARCHAR(200) NOT NULL DEFAULT '',
        detail VARCHAR(100) NOT NULL DEFAULT '',
        quantity DECIMAL(30,6) NOT NULL DEFAULT 0,
        observations BIGINT UNSIGNED NOT NULL DEFAULT 0,
        secondary_amount DECIMAL(30,6) NOT NULL DEFAULT 0,
        PRIMARY KEY (metric, period, department_id, label, detail)
    ) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
"""
VISIT_DEPARTMENT = """
    LEFT JOIN dim_room r ON r.room_key = v.room_key
    LEFT JOIN dim_department dep ON dep.dept_id = r.dept_id
"""
VALID_VISITS = 'v.visit_date_key BETWEEN 19000101 AND 20991231'
VISIT_MONTH = 'v.visit_date_key DIV 100'
DEPARTMENT_ID = 'COALESCE(dep.dept_key, 0)'
VISIT_GROUP = f'{VISIT_MONTH}, {DEPARTMENT_ID}'
LOADS = {
    'department': f"""
        INSERT INTO {STAGE} (metric, period, department_id, label)
        SELECT 'department', 0, dept_key, COALESCE(NULLIF(dept_name, ''), dept_id)
        FROM dim_department WHERE dept_key > 0
    """,
    'visits': f"""
        INSERT INTO {STAGE} (metric, period, department_id, label, quantity, observations)
        SELECT 'visits', {VISIT_GROUP}, COALESCE(NULLIF(dep.dept_name, ''), dep.dept_id, 'Unknown'),
               COUNT(*), COUNT(*)
        FROM fact_visit v {VISIT_DEPARTMENT}
        WHERE {VALID_VISITS}
        GROUP BY {VISIT_GROUP}, COALESCE(NULLIF(dep.dept_name, ''), dep.dept_id, 'Unknown')
    """,
    'stay_seconds': f"""
        INSERT INTO {STAGE} (metric, period, department_id, quantity, observations)
        SELECT 'stay_seconds', {VISIT_GROUP}, SUM(TIMESTAMPDIFF(SECOND, v.visit_entry, v.visit_exit)), COUNT(*)
        FROM fact_visit v {VISIT_DEPARTMENT}
        WHERE {VALID_VISITS} AND v.visit_exit >= v.visit_entry
        GROUP BY {VISIT_GROUP}
    """,
    'gender': f"""
        INSERT INTO {STAGE} (metric, period, department_id, label, quantity)
        SELECT 'gender', {VISIT_GROUP}, p.gender_desc, COUNT(*)
        FROM fact_visit v JOIN dim_patient p ON p.patient_key = v.patient_key {VISIT_DEPARTMENT}
        WHERE {VALID_VISITS} AND p.gender_desc IN ('Female', 'Male')
        GROUP BY {VISIT_GROUP}, p.gender_desc
    """,
    'age': f"""
        INSERT INTO {STAGE} (metric, period, department_id, label, quantity)
        SELECT 'age', period, department_id, CASE
            WHEN age_years < 13 THEN 'Child 0-12'
            WHEN age_years < 18 THEN 'Teen 13-17'
            WHEN age_years < 40 THEN 'Adult 18-39'
            WHEN age_years < 60 THEN 'Age 40-59'
            ELSE 'Senior 60+' END AS age_band, COUNT(*)
        FROM (
            SELECT {VISIT_MONTH} AS period, {DEPARTMENT_ID} AS department_id,
                   TIMESTAMPDIFF(YEAR, p.date_of_birth, v.visit_entry) AS age_years
            FROM fact_visit v JOIN dim_patient p ON p.patient_key = v.patient_key {VISIT_DEPARTMENT}
            WHERE {VALID_VISITS} AND p.date_of_birth <= DATE(v.visit_entry)
        ) AS ages
        GROUP BY period, department_id, age_band
    """,
    'gender_patients': f"""
        INSERT INTO {STAGE} (metric, period, department_id, label, quantity)
        SELECT 'gender_patients', period, dept, x AS band, COUNT(DISTINCT patient_key)
        FROM (SELECT {VISIT_MONTH} AS period, {DEPARTMENT_ID} AS dept, v.patient_key, p.gender_desc AS x
              FROM fact_visit v JOIN dim_patient p ON p.patient_key = v.patient_key {VISIT_DEPARTMENT}
              WHERE {VALID_VISITS} AND p.gender_desc IN ('Female', 'Male')) AS s
        GROUP BY period, dept, band
    """,
    'gender_patients_all': f"""
        INSERT INTO {STAGE} (metric, period, department_id, label, quantity)
        SELECT 'gender_patients', period, dept, x AS band, COUNT(DISTINCT patient_key)
        FROM (SELECT {VISIT_MONTH} AS period, -999999 AS dept, v.patient_key, p.gender_desc AS x
              FROM fact_visit v JOIN dim_patient p ON p.patient_key = v.patient_key {VISIT_DEPARTMENT}
              WHERE {VALID_VISITS} AND p.gender_desc IN ('Female', 'Male')) AS s
        GROUP BY period, dept, band
    """,
    'age_patients': f"""
        INSERT INTO {STAGE} (metric, period, department_id, label, quantity)
        SELECT 'age_patients', period, dept, CASE WHEN x < 13 THEN 'Child 0-12' WHEN x < 18 THEN 'Teen 13-17' WHEN x < 40 THEN 'Adult 18-39' WHEN x < 60 THEN 'Age 40-59' ELSE 'Senior 60+' END AS band, COUNT(DISTINCT patient_key)
        FROM (SELECT {VISIT_MONTH} AS period, {DEPARTMENT_ID} AS dept, v.patient_key, TIMESTAMPDIFF(YEAR, p.date_of_birth, v.visit_entry) AS x
              FROM fact_visit v JOIN dim_patient p ON p.patient_key = v.patient_key {VISIT_DEPARTMENT}
              WHERE {VALID_VISITS} AND p.date_of_birth <= DATE(v.visit_entry)) AS s
        GROUP BY period, dept, band
    """,
    'age_patients_all': f"""
        INSERT INTO {STAGE} (metric, period, department_id, label, quantity)
        SELECT 'age_patients', period, dept, CASE WHEN x < 13 THEN 'Child 0-12' WHEN x < 18 THEN 'Teen 13-17' WHEN x < 40 THEN 'Adult 18-39' WHEN x < 60 THEN 'Age 40-59' ELSE 'Senior 60+' END AS band, COUNT(DISTINCT patient_key)
        FROM (SELECT {VISIT_MONTH} AS period, -999999 AS dept, v.patient_key, TIMESTAMPDIFF(YEAR, p.date_of_birth, v.visit_entry) AS x
              FROM fact_visit v JOIN dim_patient p ON p.patient_key = v.patient_key {VISIT_DEPARTMENT}
              WHERE {VALID_VISITS} AND p.date_of_birth <= DATE(v.visit_entry)) AS s
        GROUP BY period, dept, band
    """,
    'diagnosis': f"""
        INSERT INTO {STAGE} (metric, period, department_id, label, quantity)
        SELECT 'diagnosis', {VISIT_GROUP}, dx.diagnosis_desc, COUNT(*)
        FROM fact_diagnosis f JOIN dim_diagnosis dx ON dx.diagnosis_key = f.diagnosis_key
        JOIN fact_visit v ON v.visit_key = f.visit_key {VISIT_DEPARTMENT}
        WHERE {VALID_VISITS} AND dx.diagnosis_desc IS NOT NULL
        GROUP BY {VISIT_GROUP}, dx.diagnosis_desc
    """,
    'appointments': f"""
        INSERT INTO {STAGE} (metric, period, department_id, label, detail, quantity)
        SELECT 'appointments', a.appointment_date_key DIV 100, {DEPARTMENT_ID},
               t.appointment_type_desc, s.appointment_status_desc, COUNT(*)
        FROM fact_appointment a
        JOIN dim_appointment_type t ON t.appointment_type_key = a.appointment_type_key
        JOIN dim_appointment_status s ON s.appointment_status_key = a.appointment_status_key
        LEFT JOIN dim_staff doctor ON doctor.staff_key = a.doctor_key
        LEFT JOIN dim_department dep ON dep.dept_id = doctor.dept_id
        WHERE a.appointment_date_key BETWEEN 19000101 AND 20991231
        GROUP BY a.appointment_date_key DIV 100, {DEPARTMENT_ID}, t.appointment_type_desc, s.appointment_status_desc
    """,
    'treatment': f"""
        INSERT INTO {STAGE} (metric, period, department_id, label, detail, quantity)
        SELECT 'treatment', {VISIT_GROUP}, t.treatment_desc, COALESCE(s.treatment_status_desc, 'Unknown'), COUNT(*)
        FROM fact_treatment f JOIN dim_treatment t ON t.treatment_key = f.treatment_key
        JOIN dim_treatment_status s ON s.treatment_status_key = f.treatment_status_key
        JOIN fact_visit v ON v.visit_key = f.visit_key {VISIT_DEPARTMENT}
        WHERE {VALID_VISITS}
        GROUP BY {VISIT_GROUP}, t.treatment_desc, COALESCE(s.treatment_status_desc, 'Unknown')
    """,
    'billing': f"""
        INSERT INTO {STAGE} (metric, period, quantity, observations)
        SELECT 'billing', bill_date_key DIV 100, COALESCE(SUM(bill_amt), 0), COUNT(*)
        FROM fact_billing WHERE bill_date_key BETWEEN 19000101 AND 20991231
        GROUP BY bill_date_key DIV 100
    """,
    'receivable': f"""
        INSERT INTO {STAGE} (metric, period, quantity)
        SELECT 'receivable', b.bill_date_key DIV 100,
               COALESCE(SUM(GREATEST(COALESCE(b.bill_amt, 0) - COALESCE(p.paid, 0), 0)), 0)
        FROM fact_billing b
        LEFT JOIN (
            SELECT p.patient_key, p.bill_ref_no, SUM(p.payment_amount) AS paid
            FROM fact_payment p JOIN dim_payment_status s USING (payment_status_key)
            WHERE s.payment_status_desc = 'Completed'
            GROUP BY p.patient_key, p.bill_ref_no
        ) p ON p.patient_key = b.patient_key AND p.bill_ref_no = b.bill_ref_no
        WHERE b.bill_date_key BETWEEN 19000101 AND 20991231
        GROUP BY b.bill_date_key DIV 100
    """,
    'vendor': f"""
        INSERT INTO {STAGE} (metric, period, label, quantity, secondary_amount)
        SELECT 'vendor', 0, COALESCE(NULLIF(v.vendor_name, ''), 'Unknown'),
               SUM(GREATEST(ROUND(COALESCE(p.supply_cost, 0) - COALESCE(p.paid, 0), 2), 0)),
               COALESCE(SUM(p.supply_cost), 0)
        FROM (
            SELECT vendor_key, supply_id, MAX(supply_cost) AS supply_cost, SUM(vendor_payment_amt) AS paid
            FROM fact_vendor_payment
            WHERE supply_id IS NOT NULL
            GROUP BY vendor_key, supply_id
        ) p LEFT JOIN dim_vendor v ON v.vendor_key = p.vendor_key
        GROUP BY COALESCE(NULLIF(v.vendor_name, ''), 'Unknown')
    """,
    'inventory': f"""
        INSERT INTO {STAGE} (metric, period, label, detail, quantity)
        SELECT 'inventory', s.period, i.material_sku, COALESCE(NULLIF(m.type_desc, ''), 'Unclassified'), s.closing_qty
        FROM (
            SELECT inventory_key, ingestion_date_key DIV 100 AS period, closing_qty,
                   ROW_NUMBER() OVER (
                       PARTITION BY inventory_key, ingestion_date_key DIV 100
                       ORDER BY ingestion_date_key DESC, ingestion_timestamp DESC, inventory_fact_key DESC
                   ) AS position
            FROM fact_inventory
            WHERE ingestion_date_key BETWEEN 19000101 AND 20991231 AND closing_qty IS NOT NULL
        ) s JOIN dim_inventory i ON i.inventory_key = s.inventory_key
        LEFT JOIN dim_medicine m ON m.medicine_key = i.medicine_key
        WHERE s.position = 1
    """,
}


def refresh(connection):
    with connection.cursor() as cursor:
        cursor.execute('SELECT DATABASE(), GET_LOCK(%s, 0)', (f'{SCHEMA}.dashboard_rollup',))
        database, lock = cursor.fetchone()
        if database != SCHEMA or lock != 1:
            raise RuntimeError('Wrong schema or another dashboard refresh is running.')

        cursor.execute('SET SESSION innodb_lock_wait_timeout = 10')
        cursor.execute("SELECT COUNT(*) FROM information_schema.tables "
                       "WHERE table_schema = DATABASE() AND table_name = %s", (TABLE,))
        table_exists = cursor.fetchone()[0]
        if not table_exists:
            cursor.execute(DDL)
        cursor.execute(f'CREATE TEMPORARY TABLE {STAGE} LIKE {TABLE}')
        connection.commit()
        cursor.execute('START TRANSACTION WITH CONSISTENT SNAPSHOT')
        counts = {}
        for metric, sql in LOADS.items():
            cursor.execute(sql)
            counts[metric] = cursor.rowcount
            print(f'KC_ROLLUP_STAGE {metric} {cursor.rowcount}', flush=True)

        cursor.execute(f"SELECT SUM(quantity) FROM {STAGE} WHERE metric = 'visits'")
        visits = int(cursor.fetchone()[0] or 0)
        cursor.execute(f'SELECT COUNT(*) FROM fact_visit v WHERE {VALID_VISITS}')
        if not all(counts.values()) or visits != cursor.fetchone()[0] or visits == 0:
            raise RuntimeError('Warehouse reporting data is incomplete or visit totals do not match.')

        cursor.execute(f'DELETE FROM {TABLE}')
        cursor.execute(f'INSERT INTO {TABLE} SELECT * FROM {STAGE}')
        if cursor.rowcount != sum(counts.values()):
            raise RuntimeError('Dashboard row count does not match staging.')
        connection.commit()
        print(f'KC_ROLLUP_READY {sum(counts.values())} {visits}', flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--host', required=True)
    parser.add_argument('--ca', required=True)
    parser.add_argument('--schema', required=True, choices=[SCHEMA])
    args = parser.parse_args()
    credentials = json.load(sys.stdin)
    try:
        with pymysql.connect(host=args.host, database=args.schema, user=credentials['username'],
                             password=credentials['password'], charset='utf8mb4', autocommit=False,
                             ssl_ca=args.ca, ssl_verify_cert=True, ssl_verify_identity=True,
                             connect_timeout=8, read_timeout=1800, local_infile=False) as connection:
            refresh(connection)
    except pymysql.MySQLError as error:
        print(f'KC_ROLLUP_FAILED {error.args[0] if error.args else "unknown"}', file=sys.stderr)
        sys.exit(1)


if __name__ == '__main__':
    main()
