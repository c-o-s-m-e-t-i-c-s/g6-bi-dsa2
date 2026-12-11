import os, re, secrets, hashlib
import pymysql
from mysql_store import Database, SCHEMA, connection_options, verify_schema
from warehouse_dashboard import COLUMNS, TABLE, dashboard_data
from native_report import report
from extensions import init_cache, historical_report
import records
from pathlib import Path
from contextlib import closing
import click
from werkzeug.middleware.proxy_fix import ProxyFix
from werkzeug.security import check_password_hash
from datetime import date, datetime, timedelta
from functools import wraps
from urllib.parse import parse_qs, urlencode, urlsplit
from uuid import UUID
from flask import Flask, g, render_template, request, redirect, url_for, session, flash, abort, jsonify

app = Flask(__name__, root_path=str(Path(__file__).resolve().parent))
init_cache(app)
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
from formatters import money, register_filters
register_filters(app)

@app.route("/")
def home():
    return render_template("home.html", page="home")

def parse_patient(f, blood_ready=False):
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
    if blood_ready and f.get("blood_type", "") not in records.BLOOD_TYPES:
        errs["blood_type"] = "Select a blood type."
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
        aid, severity, reaction = (" ".join(f.get(f"allergy_{k}_{i}", "").split()) for k in ("id", "severity", "reaction"))
        if not (aid or severity or reaction): continue
        if not aid.isascii() or not aid.isdigit() or len(aid)>10 or not 0<int(aid)<2**32 or (severity and severity not in SEVERITIES) or len(reaction)>100 or int(aid) in seen:
            errs["allergies"] = "Select distinct catalog allergies and valid optional severity/reaction."
        else:
            seen.add(int(aid)); found.append((int(aid), severity or None, reaction or None))
    return found

@app.route("/add-patient", methods=["GET", "POST"])
@login_required()
def add_patient():
    form = request.form if request.method == "POST" else {}; errs = {}
    registration = records.registration_ready(db(), PRODUCTION)
    ready = registration and (
        not PRODUCTION or ("patient_allergy", "INSERT") in records.direct_grants(db())
    ) and allergies_ready()
    blood_ready = records.blood_type_available(db())
    if request.method == "POST" and not registration: abort(403)
    if request.method == "POST":
        errs, name, bd, ct = parse_patient(form, blood_ready=blood_ready)
        allergies = parse_allergies(form, errs)
        if allergies and not ready:
            errs["allergies"] = "Allergy storage is unavailable. Nothing was saved."
            flash(errs["allergies"], "err")
        if not errs:
            try:
                if blood_ready:
                    cur = db().execute("INSERT INTO patient(full_name,birthdate,sex,blood_type,contact,insurance,created_by) VALUES(%s,%s,%s,%s,%s,%s,%s)",
                        (name, bd.isoformat(), form["sex"], form["blood_type"], ct, form.get("insurance", "").strip() or "None", session["uid"]))
                else:
                    cur = db().execute("INSERT INTO patient(full_name,birthdate,sex,contact,insurance,created_by) VALUES(%s,%s,%s,%s,%s,%s)",
                        (name, bd.isoformat(), form["sex"], ct, form.get("insurance", "").strip() or "None", session["uid"]))
                pid = cur.lastrowid; code = records.new_patient_code(db(), pid)
                db().execute("UPDATE patient SET code=%s WHERE id=%s", (code, pid))
                used = set()
                for allergen, severity, reaction in allergies:
                    match = db().execute("SELECT id FROM allergy WHERE id=%s FOR SHARE", (allergen,)).fetchone()
                    if not match: raise pymysql.DataError("Select an existing allergen from the catalog.")
                    aid = match[0]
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
                flash("Two allergy entries are the same. Nothing was saved." if error.args[0] == "duplicate allergy" else ("Select an existing allergen from the catalog." if error.args[0]=="Select an existing allergen from the catalog." else "The record has an invalid value and was not saved."), "err")
            except pymysql.Error:
                db().rollback(); app.logger.exception("Patient save failed")
                flash("The record was not saved because of a database error. Try again.", "err")
        else:
            flash("Please fix the highlighted fields.", "err")
    return render_template(
        "add_patient.html",
        form=form,
        errs=errs,
        catalog=db().execute("SELECT id,name FROM allergy ORDER BY name").fetchall() if ready else [],
        registration=registration,
        allergy_ready=ready,
        blood_ready=blood_ready,
        blood_types=records.BLOOD_TYPES,
        severities=SEVERITIES,
        page="add",
    )
@app.get("/dashboard-staff")
@app.get("/patients")
@login_required()
def patients():
    q = " ".join(request.args.get("q", "").split())[:100]
    status = request.args.get("status", "active")
    if status not in ("active", "archived", "all"): status = "active"
    raw = request.args.get("page", "1")
    page_no = max(1, int(raw)) if raw.isascii() and raw.isdigit() and len(raw) <= 6 else 1
    rows,history_available = records.master(db(), q, status, (page_no-1)*25)
    selected = request.args.get('selected')
    chosen = re.fullmatch(r'(live|history)-([0-9]{1,10})',selected) if selected else None
    if selected and not chosen: abort(404)
    origin, pid = (chosen[1],int(chosen[2])) if chosen else ((rows[0]['origin'], rows[0]['id']) if rows else ('',0))
    if origin=="history" and not history_available: abort(503)
    data = records.detail(db(),origin,pid) if pid else None
    if chosen and not data: abort(404)
    enabled = records.writable(db(),PRODUCTION) if data and origin=='live' and not data['p']['archived'] else set()
    choices = dict(records.CHOICES)
    if 'visit' in enabled:
        choices['visit','department_id'] = [(r[0],r[1]) for r in db().execute('SELECT id,name FROM department ORDER BY name')]
    if 'treatment' in enabled:
        choices['treatment','visit_id'] = [(r[0],r[1]) for r in db().execute("SELECT id,CONCAT(visit_date,' #',id) FROM visit WHERE patient_id=%s ORDER BY visit_date DESC,id DESC",(pid,))]
    if 'patient_allergy' in enabled:
        choices['patient_allergy','allergy_id'] = [(r[0],r[1]) for r in db().execute('SELECT id,name FROM allergy ORDER BY name')]
    actions = records.ACTIONS
    catalog_ready = "patient_prescription" in enabled and records.medicine_catalog_ready(db())
    if "patient_prescription" in enabled and not catalog_ready:
        actions = {**actions, "patient_prescription": records.FREE_TEXT_PRESCRIPTION}
    return render_template("patients.html", rows=rows[:25], more=len(rows)>25, q=q,status=status,n=page_no,page='patients',
            can_archive=bool(data and origin=="live" and not data["p"]["archived"] and session["role"]=="Admin" and records.archive_allowed(db(),PRODUCTION)),
            medicine_types=records.medicine_types(db()) if catalog_ready else [],
            section_titles=records.SECTION_TITLES.get(origin, ()),history_available=history_available,record=data,origin=origin,pid=pid,enabled=enabled,actions=actions,choices=choices,dates=records.DATES), {"Cache-Control":"private, no-store"}

@app.get('/patients/<origin>/<int:pid>/section/<int:section_id>')
@login_required()
def patient_section(origin, pid, section_id):
    titles = records.SECTION_TITLES.get(origin, ())
    if not 0 < pid < 2**32 or not 0 <= section_id < len(titles):
        abort(404)
    if origin == 'history' and not records.table_available(db(), 'dim_patient'):
        abort(503)
    result = records.detail(db(), origin, pid, titles[section_id])
    if result is None:
        abort(404)
    title, columns, values = result
    return render_template('_patient_section.html', title=title, columns=columns, values=values), {'Cache-Control': 'private, no-store'}

@app.get('/patients/<int:pid>')
@login_required()
def patient_detail(pid):
    return redirect(url_for('patients',selected=f'live-{pid}'))

@app.post('/patients/<int:pid>/archive')
@login_required(admin=True)
def archive_patient(pid):
    if not records.archive_allowed(db(), PRODUCTION):
        abort(403)
    if request.form.get('confirm') != 'archive':
        abort(400)
    try:
        patient = db().execute(
            f"SELECT code, archived FROM patient WHERE id=%s AND {records.REGISTERED} FOR UPDATE",
            (pid,),
        ).fetchone()
        if not patient:
            abort(404)
        if not patient['archived']:
            db().execute("UPDATE patient SET archived=1 WHERE id=%s", (pid,))
            audit("patient_archived", patient['code'])
        flash(f"Patient {patient['code']} is archived.", "ok")
    except pymysql.Error:
        db().rollback()
        flash("Unable to archive this patient. Check the database permissions.", "err")
    return redirect(url_for('patients'))


@app.get('/api/medicines')
@login_required()
def medicine_search():
    if not records.medicine_catalog_ready(db()):
        return jsonify(error="Medicine catalog unavailable"), 503, {"Cache-Control":"private, no-store"}
    if 'page' in request.args:
        page = request.args.get('page', type=int)
        if page is None or not 1 <= page <= 10000:
            return jsonify(error="Invalid page"), 400
        return jsonify(records.list_medicines(db(), request.args.get('type', ''), page)), 200, {"Cache-Control":"private, no-store"}
    return jsonify(records.search_medicines(db(), request.args.get('q', ''), request.args.get('type', ''))), 200, {"Cache-Control":"private, no-store"}


@app.post('/patients/<int:pid>/actions/<action>')
@login_required()
def patient_action(pid,action):
    if action not in records.ACTIONS: abort(404)
    if action not in records.writable(db(),PRODUCTION): abort(403)
    try:
        patient=db().execute(f"SELECT code,archived FROM patient WHERE id=%s AND {records.REGISTERED} FOR UPDATE",(pid,)).fetchone()
        if not patient: abort(404)
        if patient['archived']: abort(403)
        records.insert_action(db(),pid,session['uid'],action,request.form)
        audit('record_'+action,patient['code'])
        flash('Record saved.','ok')
    except ValueError as exc:
        db().rollback()
        flash(str(exc),'err')
    except pymysql.Error:
        db().rollback()
        flash('The record could not be saved. Check the entry and database permissions.','err')
    return redirect(url_for('patients',selected=f'live-{pid}'))

@app.get('/dashboard-admin')
@app.get('/dashboard')
@login_required(admin=True)
def dashboard():
    view=request.args.get('view','finance')
    if view=='overview': return redirect(url_for('dashboard',view='finance'))
    if view not in ('finance','inventory','operations','treatment'): abort(404)
    try:
        default_start = (date.today() - timedelta(days=365)).isoformat()
        start=date.fromisoformat(request.args.get('start') or '1900-01-01')
        end=date.fromisoformat(request.args.get('end') or '2099-12-31')
        if start>end: abort(400)
    except ValueError: abort(400)
    number=max(1,min(999999,request.args.get('page',1,type=int)))
    try:
        cards,panels,more=historical_report(
            lambda: report(db(),view,start,end,number), view,start,end,number)
    except pymysql.Error as error:
        if error.args[0] not in (1142, 1146):
            raise
        rollup = dashboard_data(db(), request.args, view)
        return render_template('rollup_dashboard.html', d=rollup, page='dash'), {'Cache-Control': 'private, no-store'}
    return render_template('dashboard.html',cards=cards,panels=panels,more=more,n=number,view=view,
        start=request.args.get('start',''),end=request.args.get('end',''),page='dash'),{'Cache-Control':'private, no-store'}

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
            return redirect(url_for('dashboard' if row['role']=='Admin' else 'patients'))
        flash("Those details do not match an active staff account.", "err")
    return render_template("login.html", form=f, page="login")

@app.route("/logout", methods=["POST"])
def logout(): session.clear(); flash("You have been logged out.", "ok"); return redirect(url_for("home"))

if __name__ == "__main__": app.run(debug=os.environ.get("FLASK_DEBUG") == "1")
