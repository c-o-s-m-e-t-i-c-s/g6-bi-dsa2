"""Patient record queries. Warehouse identifiers never enter a write statement."""

from datetime import date
from decimal import Decimal
import os
import re
import pymysql
import secrets
import string

HISTORICAL = """SELECT patient_key id,patient_id code,CONCAT_WS(' ',first_name,NULLIF(middle_name,''),last_name) full_name,
 date_of_birth birthdate,gender_desc sex,0 archived,NULL contact,'history' origin FROM dim_patient"""
REGISTERED = """EXISTS (SELECT 1 FROM audit_log a
 WHERE a.action='patient_created' AND a.detail=patient.code)"""
LIVE = f"""SELECT id,code,full_name,birthdate,sex,archived,contact,'live' origin FROM patient WHERE {REGISTERED}"""
ACTIONS = {
    "visit": ("Visit and diagnosis", ("department_id", "visit_date", "diagnosis")),
    "appointment": ("Appointment", ("appt_date", "type", "status")),
    "patient_allergy": ("Allergy", ("allergy_id", "severity", "reaction")),
    "treatment": ("Treatment", ("visit_id", "name", "status")),
    "invoice": ("Bill or payment", ("amount", "paid", "issued")),
    "patient_prescription": (
        "Prescription",
        ("medicine", "dosage", "frequency", "prescribed_on"),
    ),
}
BLOOD_TYPES = ("A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-", "Unknown")

CHOICES = {
    ("appointment", "type"): ("Diagnosis", "Treatment"),
    ("appointment", "status"): ("Scheduled", "Completed", "Cancelled", "No-show"),
    ("treatment", "status"): ("Completed", "Partially Completed", "On Hold", "Failed"),
    ("patient_allergy", "severity"): ("Mild", "Moderate", "Severe"),
}
DATES = {"appt_date", "visit_date", "issued", "prescribed_on"}


def table_available(db, table):
    try:
        db.execute(f"SELECT 1 FROM {table} LIMIT 0")
        return True
    except pymysql.Error as exc:
        if exc.args[0] in (1146, 1142):
            return False
        raise

def blood_type_available(db):
    try:
        db.execute("SELECT blood_type FROM patient LIMIT 0")
        return True
    except pymysql.Error as exc:
        if exc.args[0] in (1054, 1146, 1142):
            return False
        raise

DEFAULT_DIAGNOSES = (
    "Hypertension",
    "Type 2 Diabetes",
    "Upper Respiratory Infection",
    "Acute Bronchitis",
    "Gastritis",
    "Migraine",
    "Asthma",
    "Urinary Tract Infection",
    "Allergic Rhinitis",
    "Dermatitis",
)


def department_diagnoses(db):
    """Map each department_id (as str) to distinct diagnoses from SQL tables, plus 'Other'."""
    depts = {str(r[0]): r[1] for r in db.execute("SELECT id, name FROM department ORDER BY name")}
    by_name = {name.casefold(): set() for name in depts.values()}

    # 1. Operational visit table
    for dept_name, diag in db.execute(
        "SELECT DISTINCT d.name, TRIM(v.diagnosis) FROM visit v "
        "JOIN department d ON d.id = v.department_id "
        "WHERE v.diagnosis IS NOT NULL AND TRIM(v.diagnosis) <> ''"
    ):
        if dept_name.casefold() in by_name:
            by_name[dept_name.casefold()].add(diag)

    # 2. Warehouse fact_diagnosis (auto-detects the name column in dim_department)
    if all(table_available(db, t) for t in ("fact_diagnosis", "dim_diagnosis", "dim_department")):
        cols = {
            r[0]
            for r in db.execute(
                "SELECT column_name FROM information_schema.columns "
                "WHERE table_schema = DATABASE() AND table_name = 'dim_department'"
            )
        }
        dept_col = next((c for c in ("department_desc", "department_name", "name") if c in cols), None)
        if dept_col:
            try:
                for dept_name, diag in db.execute(
                    f"SELECT DISTINCT dep.{dept_col}, TRIM(diag.diagnosis_desc) "
                    "FROM fact_diagnosis f "
                    "JOIN dim_department dep ON dep.department_key = f.department_key "
                    "JOIN dim_diagnosis diag ON diag.diagnosis_key = f.diagnosis_key "
                    "WHERE diag.diagnosis_desc IS NOT NULL AND TRIM(diag.diagnosis_desc) <> ''"
                ):
                    if dept_name and dept_name.casefold() in by_name:
                        by_name[dept_name.casefold()].add(diag)
            except pymysql.Error as exc:
                if exc.args[0] not in (1054, 1146, 1142):
                    raise

    result = {}
    for dept_id, dept_name in depts.items():
        items = sorted(by_name.get(dept_name.casefold()) or DEFAULT_DIAGNOSES)
        if "Other" not in items:
            items.append("Other")
        result[dept_id] = items
    return result

def direct_grants(db, patient_column="code"):
    grantee = "CONCAT(QUOTE(SUBSTRING_INDEX(CURRENT_USER(),'@',1)),'@',QUOTE(SUBSTRING_INDEX(CURRENT_USER(),'@',-1)))"
    return {
        (r[0], r[1])
        for r in db.execute(
            "SELECT table_name,privilege_type FROM information_schema.table_privileges WHERE table_schema=DATABASE() AND grantee="
            + grantee
            + " UNION SELECT table_name,privilege_type FROM information_schema.column_privileges WHERE table_schema=DATABASE() "
            "AND table_name='patient' AND column_name=%s AND privilege_type='UPDATE' AND grantee="
            + grantee, (patient_column,)
        )
    }


def production_ready(db):
    return os.getenv("KC_CLINICAL_WRITES_APPROVED") == "1" and all(
        table_available(db, t)
        for t in ("allergy", "patient_allergy", "patient_prescription")
    )


def archive_allowed(db, production):
    if production:
        return production_ready(db) and {
            ("patient", "UPDATE"), ("audit_log", "INSERT")
        } <= direct_grants(db, "archived")
    return os.getenv("DB_HOST", "") in ("localhost", "127.0.0.1", "::1")


def writable(db, production):
    if production:
        if not production_ready(db):
            return set()
        grants = direct_grants(db)
        if ("audit_log", "INSERT") not in grants:
            return set()
        permitted = {table for table, privilege in grants if privilege == "INSERT"}
    elif os.getenv("DB_HOST", "") in ("localhost", "127.0.0.1", "::1"):
        permitted = set(ACTIONS)
    else:
        return set()
    return {k for k in ACTIONS if k in permitted and table_available(db, k)}


def master(db, q, status, offset):
    clauses, args = [], []
    if status != "all":
        clauses.append("archived=%s")
        args.append(status == "archived")
    if q:
        like = "%" + q.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        clauses.append(
            "(full_name LIKE %s ESCAPE '!' OR code LIKE %s ESCAPE '!' OR contact LIKE %s ESCAPE '!')"
        )
        args.extend([like] * 3)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    live = " FROM (" + LIVE + ") registered" + where
    rows = db.execute(
        "SELECT *" + live + " ORDER BY id DESC LIMIT 26 OFFSET %s", (*args, offset)
    ).fetchall()
    history_available = table_available(db, "dim_patient")
    if len(rows) < 26 and status != "archived" and history_available:
        skipped = 0
        if offset and not rows:
            skipped = max(
                0, offset - db.execute("SELECT COUNT(*)" + live, args).fetchone()[0]
            )
        rows += db.execute(
            "SELECT * FROM ("
            + HISTORICAL
            + ") historical"
            + where
            + " ORDER BY id LIMIT %s OFFSET %s",
            (*args, 26 - len(rows), skipped),
        ).fetchall()
    return rows, history_available


def detail(db, origin, pid):
    historical = origin == "history"

    def query(sql):
        return db.execute(sql, (pid,)).fetchall()

    def scalar(sql):
        return query(sql)[0][0]

    if historical:
        patient = db.execute(HISTORICAL + " WHERE patient_key=%s", (pid,)).fetchone()
    else:
        patient = db.execute(f"SELECT * FROM patient WHERE id=%s AND {REGISTERED}", (pid,)).fetchone()
    if not patient:
        return None
    sections = []

    def section(title, cols, sql):
        sections.append((title, cols, query(sql + " LIMIT 100")))

    if historical:
        cutoff = """(SELECT MAX(appointment_date_key) FROM fact_appointment JOIN dim_appointment_status USING(appointment_status_key)
          WHERE appointment_status_desc<>'In Future')"""
        next_days = scalar(
            """SELECT DATEDIFF(MIN(STR_TO_DATE(appointment_date_key,'%%Y%%m%%d')),STR_TO_DATE("""
            + cutoff
            + """,'%%Y%%m%%d'))
        FROM fact_appointment JOIN dim_appointment_status USING(appointment_status_key) WHERE patient_key=%s AND appointment_status_desc='In Future' AND appointment_date_key>"""
            + cutoff
        )
        balance = db.execute(
            """SELECT GREATEST(0,COALESCE((SELECT SUM(bill_amt) FROM fact_billing WHERE patient_key=%s),0)
         -COALESCE((SELECT SUM(payment_amount) FROM fact_payment JOIN dim_payment_status USING(payment_status_key)
         WHERE patient_key=%s AND payment_status_desc='Paid'),0))""",
            (pid, pid),
        ).fetchone()[0]
        demographics = query(
            """SELECT TIMESTAMPDIFF(YEAR,date_of_birth,STR_TO_DATE("""
            + cutoff
            + """,'%%Y%%m%%d')),blood_type FROM dim_patient WHERE patient_key=%s"""
        )[0]
        section(
            "Insurance",
            ("Company", "Type", "Policy ends"),
            "SELECT insurance_company_name,insurance_type_code,policy_end_date FROM dim_insurance WHERE patient_key=%s ORDER BY policy_end_date DESC",
        )
        section(
            "Allergies",
            ("Allergen", "Severity", "Reaction"),
            "SELECT allergy_name,severity_desc,reaction_desc FROM bridge_patient_allergy JOIN dim_allergy USING(allergy_key) WHERE patient_key=%s ORDER BY allergy_name",
        )
        section(
            "Diagnoses",
            ("Diagnosis", "Date", "Status", "Type"),
            "SELECT diagnosis_desc,diagnosis_date_key,diagnosis_status_desc,diagnosis_type_desc FROM fact_diagnosis LEFT JOIN dim_diagnosis USING(diagnosis_key) LEFT JOIN dim_diagnosis_status USING(diagnosis_status_key) LEFT JOIN dim_diagnosis_type USING(diagnosis_type_key) WHERE patient_key=%s ORDER BY diagnosis_date_key DESC,diagnosis_fact_key DESC",
        )
        section(
            "Treatments",
            ("Treatment", "Date", "Type", "Status"),
            "SELECT treatment_desc,treatment_date_key,treatment_type_desc,treatment_status_desc FROM fact_treatment LEFT JOIN dim_treatment USING(treatment_key) LEFT JOIN dim_treatment_type USING(treatment_type_key) LEFT JOIN dim_treatment_status USING(treatment_status_key) WHERE patient_key=%s ORDER BY treatment_date_key DESC,treatment_fact_key DESC",
        )
        section(
            "Medicines prescribed",
            ("Type", "ID", "Dosage key", "Frequency key"),
            "SELECT type_desc,medicine_id,dosage_key,frequency_key FROM fact_treatment_medicine LEFT JOIN dim_medicine USING(medicine_key) WHERE patient_key=%s ORDER BY visit_date_key DESC,treatment_medicine_key DESC",
        )
        section(
            "Appointments",
            ("Status", "Date", "Time"),
            "SELECT appointment_status_desc,appointment_date_key,appointment_time FROM fact_appointment LEFT JOIN dim_appointment_status USING(appointment_status_key) WHERE patient_key=%s ORDER BY appointment_date_key DESC,appointment_key DESC",
        )
    else:
        blood_expr = "NULLIF(blood_type,'Unknown')" if blood_type_available(db) else "NULL"
        demographics = query(
            f"SELECT TIMESTAMPDIFF(YEAR,birthdate,CURRENT_DATE),{blood_expr} FROM patient WHERE id=%s"
        )[0]
        balance = scalar(
            "SELECT GREATEST(0,COALESCE(SUM(amount-paid),0)) FROM invoice WHERE patient_id=%s"
        )
        next_days = scalar(
            "SELECT DATEDIFF(MIN(appt_date),CURRENT_DATE) FROM appointment WHERE patient_id=%s AND status='Scheduled' AND appt_date>CURRENT_DATE"
        )
        section(
            "Visits and diagnoses",
            ("Visit", "Date", "Department", "Diagnosis"),
            "SELECT v.id,visit_date,d.name,diagnosis FROM visit v JOIN department d ON d.id=v.department_id WHERE patient_id=%s ORDER BY visit_date DESC,v.id DESC",
        )
        section(
            "Appointments",
            ("Date", "Type", "Status", "Assigned staff"),
            "SELECT appt_date,type,status,staff.full_name FROM appointment LEFT JOIN staff ON staff.id=staff_id WHERE patient_id=%s ORDER BY appt_date DESC,appointment.id DESC",
        )
        section(
            "Treatments",
            ("Date", "Treatment", "Status"),
            "SELECT visit_date,name,status FROM treatment JOIN visit ON visit.id=treatment.visit_id WHERE patient_id=%s ORDER BY visit_date DESC,treatment.id DESC",
        )
        section(
            "Bills and payments",
            ("Date", "Billed", "Paid"),
            "SELECT issued,amount,paid FROM invoice WHERE patient_id=%s ORDER BY issued DESC,id DESC",
        )
        for table, title, cols, sql in [
            (
                "patient_allergy",
                "Allergies",
                ("Allergen", "Severity", "Reaction"),
                "SELECT name,severity,reaction FROM patient_allergy JOIN allergy ON allergy.id=allergy_id WHERE patient_id=%s ORDER BY name",
            ),
            (
                "patient_prescription",
                "Medicines prescribed",
                ("Medicine", "Dosage", "Frequency", "Date"),
                "SELECT medicine,dosage,frequency,prescribed_on FROM patient_prescription WHERE patient_id=%s ORDER BY prescribed_on DESC,id DESC",
            ),
        ]:
            if table_available(db, table):
                section(title, cols, sql)
            else:
                sections.append((title, cols, None))
    return dict(
        p=patient,
        sections=sections,
        balance=balance,
        next_days=next_days,
        age=demographics[0],
        blood=demographics[1],
    )


def insert_action(db, pid, uid, action, form):
    fields = ACTIONS[action][1]
    values = {}
    for field in fields:
        raw = form.get(field, "").strip()
        if field in DATES:
            value = date.fromisoformat(raw)
        elif field.endswith("_id"):
            if not raw.isascii() or not raw.isdigit() or not 0 < int(raw) < 2**32:
                raise ValueError("Select a valid record.")
            value = int(raw)
        elif field in ("paid", "amount"):
            if not re.fullmatch(r"\d{1,10}(\.\d{1,2})?", raw):
                raise ValueError(
                    "Enter a nonnegative amount with up to two decimal places."
                )
            value = Decimal(raw)
        else:
            if (not raw and field != "reaction") or len(raw) > 100:
                raise ValueError(
                    "Check the required fields and the 100-character limit."
                )
            if (action, field) in CHOICES and raw not in CHOICES[action, field]:
                raise ValueError("Select a listed option.")
            value = raw
        values[field] = value
    if action == "visit":
        dept_map = department_diagnoses(db)
        allowed_diags = dept_map.get(str(values["department_id"]), ["Other"])
        if values["diagnosis"] not in allowed_diags:
            raise ValueError("Select a listed diagnosis for the chosen department.")
    if action == "treatment":
        if not db.execute(
            "SELECT id FROM visit WHERE id=%s AND patient_id=%s FOR SHARE",
            (values["visit_id"], pid),
        ).fetchone():
            raise ValueError("Choose a visit belonging to this patient.")
    else:
        values["patient_id"] = pid
    if action == "appointment":
        values["staff_id"] = uid
    if action == "invoice":
        remaining = sum(
            Decimal(str(r[0]))
            for r in db.execute(
                "SELECT amount-paid FROM invoice WHERE patient_id=%s FOR SHARE", (pid,)
            )
        )
        if values["paid"] > Decimal(str(remaining)) + values["amount"]:
            raise ValueError("Payment exceeds the outstanding balance.")
        if not (values["amount"] or values["paid"]):
            raise ValueError("Enter a bill or payment amount.")
    db.execute(
        f"INSERT INTO {action} ({','.join(values)}) VALUES ({','.join(['%s']*len(values))})",
        tuple(values.values()),
    )


def registration_ready(db, production):
    if not production:
        return os.getenv("DB_HOST", "") in ("127.0.0.1", "localhost", "::1")
    return production_ready(db) and {
        ("audit_log", "INSERT"),
        ("patient", "INSERT"),
        ("patient", "UPDATE"),
    } <= direct_grants(db)

def new_patient_code(db, pid, attempts=10):
    sql = "SELECT 1 FROM patient WHERE code=%s"
    history = table_available(db, "dim_patient")
    if history:
        sql += " UNION ALL SELECT 1 FROM dim_patient WHERE patient_id=%s"
    for _ in range(attempts):
        code = f"{1_000_000 + secrets.randbelow(9_000_000)}{secrets.choice(string.ascii_uppercase)}"
        if db.execute(sql, (code, code) if history else (code,)).fetchone():
            continue
        try:
            db.execute("UPDATE patient SET code=%s WHERE id=%s", (code, pid))
        except pymysql.IntegrityError as error:
            raise pymysql.DataError("Patient ID collision.") from error
        return code
    raise pymysql.DataError("No unused patient ID found.")