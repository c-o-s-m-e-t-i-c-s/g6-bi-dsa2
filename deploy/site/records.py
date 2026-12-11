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
        ("medicine_id", "dosage", "frequency", "prescribed_date"),
    ),
}
BLOOD_TYPES = ("A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-", "Unknown")

CHOICES = {
    ("appointment", "type"): ("Diagnosis", "Treatment"),
    ("appointment", "status"): ("Scheduled", "Completed", "Cancelled", "No-show"),
    ("treatment", "status"): ("Completed", "Partially Completed", "On Hold", "Failed"),
    ("patient_allergy", "severity"): ("Mild", "Moderate", "Severe"),
}
FREE_TEXT_PRESCRIPTION = ("Prescription", ("medicine", "dosage", "frequency", "prescribed_on"))
DATES = {"appt_date", "visit_date", "issued", "prescribed_date", "prescribed_on"}


def table_available(db, table):
    columns = "medicine, dosage, frequency, prescribed_on" if table == "patient_prescription" else "1"
    try:
        db.execute(f"SELECT {columns} FROM {table} LIMIT 0")
        return True
    except pymysql.Error as exc:
        if exc.args[0] in (1054, 1142, 1143, 1146):
            return False
        raise

def medicine_catalog_ready(db):
    try:
        db.execute("SELECT c.medicine_id,c.medicine_name,m.type_desc,m.strength_num,u.unit_code FROM medicine_catalog c JOIN dim_medicine m ON m.medicine_id=c.medicine_id LEFT JOIN dim_unit_of_measure u ON u.unit_key=m.strength_unit_key LIMIT 0")
        db.execute("SELECT medicine_id FROM patient_prescription LIMIT 0")
        return db.execute("SELECT 1 FROM medicine_catalog LIMIT 1").fetchone() is not None
    except pymysql.Error as exc:
        if exc.args[0] in (1054, 1142, 1143, 1146):
            return False
        raise


def medicine_types(db):
    return [r[0] for r in db.execute("SELECT DISTINCT type_desc FROM dim_medicine WHERE type_desc IS NOT NULL AND TRIM(type_desc)<>'' ORDER BY type_desc")]


def search_medicines(db, query, medicine_type):
    query, medicine_type = query.strip(), medicine_type.strip()
    if not 3 <= len(query) <= 100 or not 1 <= len(medicine_type) <= 50:
        return []
    prefix = query.replace('!', '!!').replace('%', '!%').replace('_', '!_') + '%'
    rows = db.execute("""SELECT c.medicine_id,c.medicine_name,m.type_desc,m.strength_num,u.unit_code
        FROM medicine_catalog c JOIN dim_medicine m ON m.medicine_id=c.medicine_id
        LEFT JOIN dim_unit_of_measure u ON u.unit_key=m.strength_unit_key
        WHERE m.type_desc=%s AND (c.medicine_id LIKE %s ESCAPE '!' OR c.medicine_name LIKE %s ESCAPE '!')
        ORDER BY c.medicine_name,c.medicine_id LIMIT 20""", (medicine_type,prefix,prefix))
    return [dict(medicine_id=r[0],medicine_name=r[1],medicine_type=r[2],strength=str(r[3]) if r[3] is not None else '',unit=r[4] or '') for r in rows]


def list_medicines(db, medicine_type, page=1):
    medicine_type = medicine_type.strip()
    if not 1 <= len(medicine_type) <= 50 or not 1 <= page <= 10000:
        return dict(items=[], more=False)
    rows = list(db.execute("""SELECT c.medicine_id,c.medicine_name,m.type_desc,m.strength_num,u.unit_code
        FROM medicine_catalog c JOIN dim_medicine m ON m.medicine_id=c.medicine_id
        LEFT JOIN dim_unit_of_measure u ON u.unit_key=m.strength_unit_key
        WHERE m.type_desc=%s ORDER BY c.medicine_name,c.medicine_id LIMIT 101 OFFSET %s""", (medicine_type,(page-1)*100)))
    return dict(items=[dict(medicine_id=r[0],medicine_name=r[1],medicine_type=r[2],strength=str(r[3]) if r[3] is not None else '',unit=r[4] or '') for r in rows[:100]], more=len(rows)>100)


def blood_type_available(db):
    try:
        db.execute("SELECT blood_type FROM patient LIMIT 0")
        return True
    except pymysql.Error as exc:
        if exc.args[0] in (1054, 1146, 1142):
            return False
        raise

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
        clinical_approved = production_ready(db)
        prescriptions_approved = os.getenv("KC_PRESCRIPTION_WRITES_APPROVED") == "1"
        if not (clinical_approved or prescriptions_approved):
            return set()
        grants = direct_grants(db)
        if ("audit_log", "INSERT") not in grants:
            return set()
        permitted = {table for table, privilege in grants if privilege == "INSERT"}
        if not clinical_approved:
            permitted &= {"patient_prescription"}
    elif os.getenv("DB_HOST", "") in ("localhost", "127.0.0.1", "::1"):
        permitted = set(ACTIONS)
    else:
        return set()
    return {k for k in ACTIONS if k in permitted and table_available(db, k)
            and (k != "patient_allergy" or table_available(db, "allergy"))}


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


SECTION_TITLES = {
    "history": ("Insurance", "Allergies", "Diagnoses", "Treatments", "Medicines prescribed", "Appointments"),
    "live": ("Visits and diagnoses", "Appointments", "Treatments", "Bills and payments", "Allergies", "Medicines prescribed"),
}


def detail(db, origin, pid, selected_section=None):
    if origin not in SECTION_TITLES:
        raise ValueError("Invalid patient origin")
    if selected_section is not None and selected_section not in SECTION_TITLES[origin]:
        raise ValueError("Invalid patient section")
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
        if title == selected_section:
            sections.append((title, cols, query(sql + " LIMIT 100")))

    if historical:
        cutoff = """(SELECT MAX(appointment_date_key) FROM fact_appointment JOIN dim_appointment_status USING(appointment_status_key)
          WHERE appointment_status_desc<>'In Future')"""
        if selected_section is None:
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
        if selected_section is None:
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
                ("Medicine ID", "Medicine", "Type", "Dosage", "Frequency", "Date"),
                "SELECT medicine_id,medicine,medicine_type,dosage,frequency,prescribed_on FROM patient_prescription WHERE patient_id=%s ORDER BY prescribed_on DESC,id DESC",
            ),
        ]:
            if title != selected_section:
                continue
            if table_available(db, table) and (table != "patient_allergy" or table_available(db, "allergy")):
                if table == "patient_prescription":
                    try:
                        db.execute("SELECT medicine_id FROM patient_prescription LIMIT 0")
                    except pymysql.Error as exc:
                        if exc.args[0] != 1054:
                            raise
                        cols = cols[1:]
                        sql = sql.replace("SELECT medicine_id,", "SELECT ", 1)
                section(title, cols, sql)
            else:
                sections.append((title, cols, None))
    if selected_section is not None:
        return sections[0]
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
    if action == "patient_prescription" and not medicine_catalog_ready(db):
        fields = FREE_TEXT_PRESCRIPTION[1]
    values = {}
    for field in fields:
        raw = form.get(field, "").strip()
        if field in DATES:
            value = date.fromisoformat(raw)
        elif field == "medicine_id":
            if not raw or len(raw) > 20:
                raise ValueError("Select a medicine from the catalog.")
            match = db.execute("SELECT c.medicine_id,c.medicine_name,m.type_desc FROM medicine_catalog c JOIN dim_medicine m ON m.medicine_id=c.medicine_id WHERE c.medicine_id=%s", (raw,)).fetchone()
            if not match or not match[1] or not match[1].strip() or not match[2] or not match[2].strip() or len(match[1]) > 255 or len(match[2]) > 50:
                raise ValueError("Select a medicine with valid catalog details.")
            if form.get("medicine_type", "").strip() != match[2]:
                raise ValueError("Select a medicine belonging to the chosen type.")
            value = match[0]
            values["medicine"], values["medicine_type"] = match[1], match[2]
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
            limit = {"medicine_type": 50, "severity": 50}.get(field, 100)
            optional = action == "patient_allergy" and field in ("severity", "reaction")
            if (not raw and not optional) or len(raw) > limit:
                raise ValueError(
                    f"Check {field.replace(chr(95), chr(32))}: maximum {limit} characters."
                )
            if (action, field) in CHOICES and raw not in CHOICES[action, field] and not (optional and not raw):
                raise ValueError("Select a listed option.")
            value = raw or None
        values["prescribed_on" if field == "prescribed_date" else field] = value
    if action == "patient_allergy":
        if not db.execute("SELECT id FROM allergy WHERE id=%s FOR SHARE", (values["allergy_id"],)).fetchone():
            raise ValueError("Select an existing allergy.")
        if db.execute("SELECT 1 FROM patient_allergy WHERE patient_id=%s AND allergy_id=%s", (pid, values["allergy_id"])).fetchone():
            raise ValueError("This allergy is already recorded for the patient.")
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
    registration_approved = os.getenv("KC_PATIENT_REGISTRATION_APPROVED") == "1"
    return (registration_approved or production_ready(db)) and {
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
