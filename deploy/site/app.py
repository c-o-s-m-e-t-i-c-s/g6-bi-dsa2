import os, re, secrets, hashlib
import pymysql
from mysql_store import Database, SCHEMA, connection_options, verify_schema
from warehouse_dashboard import COLUMNS, TABLE, dashboard_data
from pathlib import Path
from contextlib import closing
import click
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash
from datetime import date, datetime, timedelta
from functools import wraps
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID
from flask import Flask, g, render_template, request, redirect, url_for, session, flash, abort

app = Flask(__name__, root_path=str(Path(__file__).resolve().parent))
PRODUCTION = os.environ.get('APP_ENV') == 'production'
app.secret_key = os.environ.get("SECRET_KEY", "dev-change-me")
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax",
                  SESSION_COOKIE_SECURE=PRODUCTION, PERMANENT_SESSION_LIFETIME=timedelta(hours=8))
STAFF_PASSWORD_HASHES = {str(i): os.environ.get(f'STAFF_PASSWORD_HASH_{i}', '') for i in range(1, 5)}
if PRODUCTION:
    if len(app.secret_key) < 32:
        raise RuntimeError('Production SECRET_KEY must contain at least 32 characters.')
    connection_options()  # Validate schema, private credentials and TLS without connecting.
    if any(not value.startswith(('scrypt:', 'pbkdf2:')) or value.count('$') != 2
           for value in STAFF_PASSWORD_HASHES.values()):
        raise RuntimeError('Configure individual Werkzeug STAFF_PASSWORD_HASH_1 through _4 values.')
    # One trusted loopback Nginx proxy; it must overwrite X-Forwarded-Proto.
    app.wsgi_app = ProxyFix(app.wsgi_app, x_proto=1)


def power_bi_report_url(value):
    """Allow private reports and authenticated embeds on the Power BI service."""
    try:
        url = urlsplit(value)
        if url.scheme != 'https' or url.netloc != 'app.powerbi.com':
            return None
        if url.path == '/reportEmbed':
            params = parse_qs(url.query, strict_parsing=True, max_num_fields=12)
            report_id, = params['reportId']
            query = {
                'reportId': str(UUID(report_id)),
                'autoAuth': 'true',
                'navContentPaneEnabled': 'false',
                'filterPaneEnabled': 'false',
            }
            if 'ctid' in params:
                tenant_id, = params['ctid']
                query['ctid'] = str(UUID(tenant_id))
            return 'https://app.powerbi.com/reportEmbed?' + urlencode(query)
        match = re.fullmatch(r'/groups/(me|[0-9a-fA-F-]{36})/reports/([0-9a-fA-F-]{36})/?', url.path)
        if match:
            workspace, report_id = match.groups()
            workspace = workspace if workspace == 'me' else str(UUID(workspace))
            return f'https://app.powerbi.com/groups/{workspace}/reports/{UUID(report_id)}'
    except (KeyError, ValueError):
        return None
    return None


POWER_BI_ADMIN_REPORT_URL = power_bi_report_url(os.getenv('KC_POWER_BI_ADMIN_REPORT_URL', ''))


def db():
    if "db" not in g:
        g.db = Database()
    return g.db


@app.teardown_appcontext
def close(_):
    connection = g.pop("db", None)
    if connection:
        connection.close()


@app.cli.command('seed-demo-data')
@click.option('--confirm-schema', required=True, type=click.Choice([SCHEMA]))
@click.option('--confirm-synthetic', is_flag=True, required=True)
def seed_demo_data(confirm_schema, confirm_synthetic):
    """Populate an initialized but completely empty project schema, once."""
    if not confirm_synthetic:
        raise click.ClickException('Explicit synthetic confirmation is required.')
    from bootstrap_mysql import seed_database
    with closing(Database('BOOTSTRAP_DB_')) as connection:
        seed_database(connection)
    click.echo('Seeded explicitly synthetic demo data in the confirmed project MySQL schema.')


def audit(action, detail=""):
    db().execute("INSERT INTO audit_log(staff_id,action,detail) VALUES(%s,%s,%s)", (session.get("uid"), action, detail)); db().commit()

def login_required(admin=False):
    def deco(f):
        @wraps(f)
        def w(*a, **k):
            expected = STAFF_PASSWORD_HASHES.get(str(session.get('uid')), '')
            authenticated = not PRODUCTION or (expected and secrets.compare_digest(
                session.get('auth_version', ''), hashlib.sha256(expected.encode()).hexdigest()))
            if "uid" not in session or not authenticated:
                flash("Please log in with your staff credentials first.", "err"); return redirect(url_for("login", next=request.path))
            if admin and session.get("role") != "Admin": abort(403)
            return f(*a, **k)
        return w
    return deco

@app.before_request
def csrf():
    if request.endpoint == 'health':
        return
    session.setdefault("csrf", secrets.token_hex(16))
    if request.method == "POST" and request.form.get("csrf") != session["csrf"]: abort(400)
@app.context_processor
def ctx(): return dict(csrf=session.get("csrf"), user=session.get("name"), role=session.get("role"), production=PRODUCTION,
                            has_admin_report=bool(POWER_BI_ADMIN_REPORT_URL))
@app.errorhandler(403)
def e403(e): return render_template("msg.html", title="Admin access only", text="Your role does not have access to this page."), 403
@app.errorhandler(404)
def e404(e): return render_template("msg.html", title="Page not found", text="That page does not exist."), 404

def one(sql, *a): return db().execute(sql, a).fetchone()[0] or 0
def money(v): return f"${v:,.2f}"
app.jinja_env.filters["money"] = money

@app.route("/")
def home():
    return render_template("home.html", page="home")

def parse_patient(f):
    errs = {}; parts = {k: " ".join(f.get(k, "").split()) for k in ("first_name", "middle_name", "last_name")}
    for key, value in parts.items():
        if (not value and key != "middle_name") or len(value) > 80 or (value and not re.fullmatch(r"[A-Za-zÀ-ÿ.\-' ]+", value)):
            errs[key] = "Enter a valid name (up to 80 letters)."
    try:
        bd = datetime.strptime(f.get("birthdate", "").strip(), "%m/%d/%Y").date()
        if bd > date.today() or bd.year < 1900: raise ValueError
    except ValueError: bd = None; errs["birthdate"] = "Use MM/DD/YYYY (not a future date)."
    ct = re.sub(r"[\s\-]", "", f.get("contact", ""))
    if not re.fullmatch(r"09\d{9}", ct): errs["contact"] = "Use format 09XX XXX XXXX."
    if f.get("sex", "") not in ("Female", "Male"): errs["sex"] = "Select a sex."
    if len(f.get("insurance", "").strip()) > 80: errs["insurance"] = "Use 80 characters or fewer."
    return errs, " ".join(v for v in parts.values() if v), bd, ct

SEVERITIES = ("Mild", "Moderate", "Severe")

def allergies_ready():
    """False until the approved 0002 migration and SELECT grants exist."""
    try:
        db().execute("SELECT id,name FROM allergy WHERE 1=0")
        db().execute("SELECT patient_id,allergy_id,severity,reaction FROM patient_allergy WHERE 1=0")
        return True
    except (pymysql.err.ProgrammingError, pymysql.err.OperationalError) as error:
        if error.args[0] in (1146, 1142): return False
        raise

def parse_allergies(f, errs):
    found, seen = [], set()
    for i in range(1, 4):
        name, severity, reaction = (" ".join(f.get(f"allergy_{k}_{i}", "").split()) for k in ("name", "severity", "reaction"))
        if not (name or severity or reaction): continue
        if not name or len(name) > 100 or severity not in SEVERITIES or len(reaction) > 100 or name.casefold() in seen:
            errs["allergies"] = "Each allergy needs a unique name and a severity (100 characters maximum)."
        seen.add(name.casefold()); found.append((name, severity, reaction or None))
    return found

@app.route("/add-patient", methods=["GET", "POST"])
@login_required()
def add_patient():
    form = request.form if request.method == "POST" else {}; errs = {}
    ready = allergies_ready()
    if request.method == "POST":
        errs, name, bd, ct = parse_patient(form)
        allergies = parse_allergies(form, errs)
        if allergies and not ready:
            errs["allergies"] = "Allergy storage is unavailable. Nothing was saved."
            flash(errs["allergies"], "err")
        if not errs:
            try:
                cur = db().execute("INSERT INTO patient(full_name,birthdate,sex,contact,insurance,created_by) VALUES(%s,%s,%s,%s,%s,%s)",
                    (name, bd.isoformat(), form["sex"], ct, form.get("insurance", "").strip() or "None", session["uid"]))
                pid = cur.lastrowid; code = f"PT-{pid:06d}"
                db().execute("UPDATE patient SET code=%s WHERE id=%s", (code, pid))
                used = set()
                for allergen, severity, reaction in allergies:
                    db().execute("INSERT IGNORE INTO allergy(name) VALUES(%s)", (allergen,))
                    aid = db().execute("SELECT id FROM allergy WHERE name=%s FOR SHARE", (allergen,)).fetchone()[0]
                    if aid in used:  # names equal under the database collation
                        raise pymysql.DataError("duplicate allergy")
                    used.add(aid)
                    db().execute("INSERT INTO patient_allergy(patient_id,allergy_id,severity,reaction) VALUES(%s,%s,%s,%s)", (pid, aid, severity, reaction))
                audit("patient_created", code)  # commits patient and audit row together
                flash(f"Record saved. Patient ID: {code}", "ok"); return redirect(url_for("patient_detail", pid=pid))
            except pymysql.IntegrityError as error:
                db().rollback()
                flash("A patient with this name and birthdate already exists." if error.args[0] == 1062 else "The record could not be saved.", "err")
            except pymysql.DataError as error:
                db().rollback()
                flash("Two allergy entries are the same. Nothing was saved." if error.args[0] == "duplicate allergy" else "The record has an invalid value and was not saved.", "err")
            except pymysql.Error:
                db().rollback(); app.logger.exception("Patient save failed")
                flash("The record was not saved because of a database error. Try again.", "err")
        else:
            flash("Please fix the highlighted fields.", "err")
    return render_template("add_patient.html", form=form, errs=errs, allergy_ready=ready, severities=SEVERITIES, page="add")

@app.get("/patients")
@login_required()
def patients():
    q = " ".join(request.args.get("q", "").split())[:100]
    status = request.args.get("status", "active")
    if status not in ("active", "archived", "all"): status = "active"
    raw = request.args.get("page", "1")
    page_no = max(1, int(raw)) if raw.isascii() and raw.isdigit() and len(raw) <= 6 else 1
    where, args = ["1=1"], []
    if status != "all": where.append("archived=%s"); args.append(status == "archived")
    if q:
        like = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"
        where.append("(full_name LIKE %s OR code LIKE %s OR contact LIKE %s)"); args += [like] * 3
    rows = db().execute("SELECT id,code,full_name,birthdate,sex,archived FROM patient WHERE " + " AND ".join(where)
                        + " ORDER BY id DESC LIMIT 26 OFFSET %s", (*args, (page_no - 1) * 25)).fetchall()
    return render_template("patients.html", rows=rows[:25], more=len(rows) > 25, q=q, status=status,
                           n=page_no, page="patients"), {"Cache-Control": "private, no-store"}

@app.get("/patients/<int:pid>")
@login_required()
def patient_detail(pid):
    p = db().execute("SELECT * FROM patient WHERE id=%s", (pid,)).fetchone()
    if not p: abort(404)
    visits = db().execute("SELECT v.visit_date,d.name,v.diagnosis FROM visit v JOIN department d ON d.id=v.department_id "
                          "WHERE v.patient_id=%s ORDER BY v.visit_date DESC LIMIT 100", (pid,)).fetchall()
    appts = db().execute("SELECT appt_date,type,status FROM appointment WHERE patient_id=%s ORDER BY appt_date DESC LIMIT 100", (pid,)).fetchall()
    allergies = db().execute("SELECT a.name,pa.severity,pa.reaction FROM patient_allergy pa JOIN allergy a ON a.id=pa.allergy_id "
                             "WHERE pa.patient_id=%s ORDER BY a.name", (pid,)).fetchall() if allergies_ready() else None
    return render_template("patient.html", allergies=allergies, p=p, visits=visits, appts=appts, page="patients"), {"Cache-Control": "private, no-store"}

@app.route("/dashboard")
@login_required()
def dashboard():
    view = request.args.get("view", "overview")
    if view not in ("overview", "finance", "operations", "inventory", "treatment"): abort(404)
    if view in ("finance", "inventory") and session["role"] != "Admin": abort(403)
    d = dashboard_data(db(), request.args, view)
    return render_template("dashboard.html", d=d, page="dash")

@app.get('/dashboard/power-bi')
@login_required(admin=True)
def admin_power_bi():
    if not POWER_BI_ADMIN_REPORT_URL:
        abort(404)
    return render_template(
        'admin_power_bi.html', report_url=POWER_BI_ADMIN_REPORT_URL,
        embedded=urlsplit(POWER_BI_ADMIN_REPORT_URL).path == '/reportEmbed',
        title='Admin Dashboard | Kacchan Care Hospital', page='dash',
    ), {'Cache-Control': 'private, no-store'}


@app.route("/about")
def about(): return render_template("about.html", page="about")
@app.route("/contact")
def contact(): return render_template("contact.html", page="contact")


@app.get('/health/')
def health():
    """Read-only database readiness without returning records or counts."""
    try:
        with closing(Database()) as connection:
            connection.execute('START TRANSACTION READ ONLY')
            verify_schema(connection)
            connection.execute(f"SELECT {COLUMNS} FROM {TABLE} WHERE 1=0")
            if connection.execute(f"SELECT 1 FROM {TABLE} WHERE metric = 'visits' LIMIT 1").fetchone() is None:
                raise RuntimeError('Warehouse dashboard data is unavailable.')
        return {'status': 'ok'}
    except (pymysql.Error, RuntimeError):
        return {'status': 'database_unavailable'}, 503

@app.route("/login", methods=["GET", "POST"])
def login():
    f = request.form if request.method == "POST" else {}
    if request.method == "POST":
        row = db().execute("SELECT * FROM staff WHERE id=%s AND department_id=%s AND role=%s AND lower(full_name)=lower(%s) AND active=1",
            (f.get("staff_id", "").strip() or 0, f.get("department_id", "").strip() or 0, f.get("role", "").strip().title(), " ".join(f.get("full_name", "").split()))).fetchone() \
            if f.get("staff_id", "").strip().isdigit() and f.get("department_id", "").strip().isdigit() else None
        password_hash = STAFF_PASSWORD_HASHES.get(str(row['id']), '') if row else ''
        verified = not PRODUCTION or (password_hash and check_password_hash(password_hash, f.get('password', '')))
        if row and verified:
            session.clear(); session.update(uid=row["id"], name=row["full_name"], role=row["role"], csrf=secrets.token_hex(16))
            if PRODUCTION:
                session['auth_version'] = hashlib.sha256(password_hash.encode()).hexdigest()
                session.permanent = True
            audit("login")
            nxt = request.args.get("next", ""); return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") and "\\" not in nxt else url_for("dashboard"))
        flash("Those details do not match an active staff account.", "err")
    return render_template("login.html", form=f, page="login")

@app.route("/logout", methods=["POST"])
def logout(): session.clear(); flash("You have been logged out.", "ok"); return redirect(url_for("home"))

if __name__ == "__main__": app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
