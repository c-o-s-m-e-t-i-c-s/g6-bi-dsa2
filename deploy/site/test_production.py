"""Isolated production authentication and persistence checks; no committed DB use."""
import importlib.util
from contextlib import closing
import os
from pathlib import Path
import pymysql
from mysql_store import Database
from bootstrap_mysql import create_baseline, seed_database

warehouse_path = Path(__file__).resolve().parents[1] / 'warehouse' / 'refresh_dashboard.py'
warehouse_spec = importlib.util.spec_from_file_location('refresh_dashboard', warehouse_path)
warehouse = importlib.util.module_from_spec(warehouse_spec)
warehouse_spec.loader.exec_module(warehouse)
import unittest
from unittest.mock import patch

from markupsafe import escape
from werkzeug.security import generate_password_hash


@unittest.skipUnless(os.getenv('MYSQL_INTEGRATION_TEST') == '1', 'Requires an isolated empty MySQL 8 project schema.')
class ProductionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.passwords = {str(i): f'inert-individual-test-password-{i}' for i in range(1, 5)}
        environment = {'APP_ENV': 'production', 'SECRET_KEY': 'inert-production-test-key-1234567890',
                       **{key: value for key, value in os.environ.items() if key.startswith(('DB_', 'BOOTSTRAP_DB_'))}}
        environment.update({f'STAFF_PASSWORD_HASH_{i}': generate_password_hash(password, method='pbkdf2:sha256:1000')
                            for i, password in cls.passwords.items()})
        with patch.dict(os.environ, environment, clear=True):
            spec = importlib.util.spec_from_file_location('isolated_hospital', Path(__file__).with_name('app.py'))
            cls.module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(cls.module)
        cls.app = cls.module.app
        cls.app.config['TESTING'] = True
        with closing(Database('BOOTSTRAP_DB_')) as connection:
            create_baseline(connection)
            seed_database(connection)
            connection.execute(warehouse.DDL)
            # A different year and count from the old seeded operations tables.
            rows = [
                ('department', 0, 12, 'Fixture Department', '', 0, 0, 0),
                ('visits', 202501, 12, 'Fixture Department', '', 127, 127, 0),
                ('stay_seconds', 202501, 12, '', '', 18000, 2, 0),
                ('age', 202501, 12, 'Adult 18-39', '', 20, 0, 0),
                ('gender', 202501, 12, 'Female', '', 64, 0, 0),
                ('diagnosis', 202501, 12, 'Fixture Diagnosis', '', 42, 0, 0),
                ('appointments', 202501, 12, 'Diagnosis', 'No show', 8, 0, 0),
                ('appointments', 202501, 12, 'Treatment', 'Completed', 72, 0, 0),
                ('treatment', 202501, 12, 'Fixture Treatment', 'Completed', 11, 0, 0),
                ('treatment', 202501, 12, 'Fixture Treatment', 'Planned', 1, 0, 0),
                ('billing', 202601, 0, '', '', 1250, 3, 0),
                ('receivable', 202601, 0, '', '', 250, 0, 0),
                ('vendor', 0, 0, 'Fixture Vendor', '', 25, 0, 128),
                ('inventory', 202501, 0, 'SKU-001', 'Category One', 52, 0, 0),
                ('inventory', 202502, 0, 'SKU-001', 'Category One', 103, 0, 0),
            ]
            for row in rows:
                connection.execute(
                    'INSERT INTO kc_dashboard_rollup VALUES (%s,%s,%s,%s,%s,%s,%s,%s)', row
                )
            for sql in Path(__file__).with_name('warehouse_test_fixture.sql').read_text().split(';'):
                if sql.strip(): connection.execute(sql)
            connection.commit()

    def setUp(self):
        from extensions import cache
        with self.app.app_context():
            cache.clear()
        self.client = self.app.test_client()

    def login(self, identifier='1', password=None):
        self.client.get('/login', base_url='https://localhost')
        with self.client.session_transaction() as state:
            csrf = state['csrf']
        values = {'1': ('Ana Reyes', 'Admin', '1'), '2': ('Ben Cruz', 'Staff', '2'),
                  '3': ('Carla Dizon', 'Staff', '3'), '4': ('Dan Lopez', 'Admin', '7')}
        name, role, department = values[identifier]
        return self.client.post('/login', base_url='https://localhost', data={
            'csrf': csrf, 'staff_id': identifier, 'full_name': name,
            'role': role, 'department_id': department, 'password': password or ''})

    def test_documented_identity_without_password_cannot_access(self):
        self.assertEqual(self.login().status_code, 200)
        self.assertEqual(self.client.get('/dashboard').status_code, 302)
        self.assertEqual(self.client.get('/add-patient').status_code, 302)

    def test_individual_passwords_and_role_permissions(self):
        self.assertEqual(self.login('2', self.passwords['1']).status_code, 200)
        self.assertEqual(self.login('2', self.passwords['2']).location, '/patients')
        self.assertEqual(self.client.get('/dashboard', base_url='https://localhost').status_code, 403)
        self.assertEqual(self.client.get('/dashboard?view=finance', base_url='https://localhost').status_code, 403)
        self.assertEqual(self.client.get('/dashboard?view=inventory', base_url='https://localhost').status_code, 403)

    def test_admin_cookie_and_csrf(self):
        response = self.login('1', self.passwords['1'])
        self.assertEqual(response.status_code, 302)
        self.assertIn('Secure', response.headers['Set-Cookie'])
        self.assertIn('HttpOnly', response.headers['Set-Cookie'])
        self.assertEqual(self.client.get('/dashboard?view=finance', base_url='https://localhost').status_code, 200)
        self.assertEqual(self.client.post('/add-patient', base_url='https://localhost', data={}).status_code, 400)

    def test_admin_power_bi_report_requires_admin(self):
        self.assertEqual(self.client.get('/dashboard/power-bi').status_code, 302)
        self.login('2', self.passwords['2'])
        self.assertEqual(self.client.get('/dashboard/power-bi', base_url='https://localhost').status_code, 403)
        self.login('1', self.passwords['1'])
        self.assertEqual(self.client.get('/dashboard/power-bi', base_url='https://localhost').status_code, 404)
        embed = self.module.power_bi_report_url(
            'https://app.powerbi.com/reportEmbed?reportId=12345678-1234-1234-1234-123456789abc&autoAuth=true'
        )
        with patch.object(self.module, 'POWER_BI_ADMIN_REPORT_URL', embed):
            response = self.client.get('/dashboard/power-bi', base_url='https://localhost')
            self.assertEqual(response.status_code, 200)
            self.assertIn(escape(embed).encode(), response.data)
            self.assertIn(b'navContentPaneEnabled=false', response.data)
            self.assertIn(b'filterPaneEnabled=false', response.data)
            self.assertNotIn(b'Open in Power BI', response.data)
            self.assertNotIn(b'Back to Dashboard', response.data)
            self.assertEqual(response.headers['Cache-Control'], 'private, no-store')


    def test_private_power_bi_link_without_embedded_report(self):
        self.login('1', self.passwords['1'])
        link = 'https://app.powerbi.com/groups/me/reports/12345678-1234-1234-1234-123456789abc'
        with patch.object(self.module, 'POWER_BI_ADMIN_REPORT_URL', link):
            response = self.client.get('/dashboard/power-bi', base_url='https://localhost')
            self.assertEqual(response.status_code, 200)
            self.assertIn(link.encode(), response.data)
            self.assertNotIn(b'<iframe', response.data)

    def test_legacy_identity_session_cannot_bypass_password(self):
        with self.client.session_transaction() as state:
            state.update(uid=1, role='Admin', name='Ana Reyes')
        self.assertEqual(self.client.get('/dashboard').status_code, 302)

    def test_health_is_read_only_and_does_not_return_records(self):
        response = self.client.get('/health/')
        self.assertEqual(response.json, {'status': 'ok'})
        self.assertNotIn('Set-Cookie', response.headers)

    def test_missing_database_does_not_initialize(self):
        with patch.object(self.module, 'Database', side_effect=pymysql.OperationalError('private endpoint')):
            response = self.client.get('/health/')
            self.assertEqual(response.status_code, 503)
            self.assertNotIn(b'private', response.data)

    def test_initializer_refuses_existing_database(self):
        with closing(Database('BOOTSTRAP_DB_')) as connection:
            with self.assertRaises(RuntimeError):
                create_baseline(connection)
            with self.assertRaises(RuntimeError):
                seed_database(connection)

    def test_seed_is_isolated_and_public_report_works(self):
        with closing(Database('BOOTSTRAP_DB_')) as connection:
            self.assertGreaterEqual(connection.execute('SELECT COUNT(*) FROM patient').fetchone()[0], 400)
        self.assertEqual(self.client.get('/').status_code, 200)
        self.login('1', self.passwords['1'])
        for view in ('finance', 'operations', 'inventory', 'treatment'):
            self.assertEqual(self.client.get('/dashboard?view='+view, base_url='https://localhost').status_code, 200)

    def test_dashboard_uses_warehouse_filters_and_tab_specific_dates(self):
        self.login('1', self.passwords['1'])
        def page(query):
            response = self.client.get('/dashboard' + query, base_url='https://localhost')
            self.assertEqual(response.status_code, 200)
            return response.get_data(as_text=True)

        self.assertIn('$1,400.00',page(''))
        self.assertIn('50.00%',page(''))
        self.assertIn('$55.00',page(''))
        self.assertIn('Fixture Vendor',page(''))
        self.assertIn('SKU-001',page('?view=inventory'))
        self.assertIn('<td>23</td>',page('?view=inventory'))
        self.assertIn('No records match',page('?view=inventory&end=2020-01-01'))
        self.assertIn('Not Tolerated',page('?view=treatment'))
        self.assertIn('Antibiotic',page('?view=treatment'))
        self.assertIn('Distinct patients',page('?view=operations'))

    def test_dashboard_falls_back_when_warehouse_access_is_denied(self):
        self.login('1', self.passwords['1'])
        with patch.object(self.module, 'report', side_effect=pymysql.OperationalError(1142, 'fixture denial')):
            response = self.client.get('/dashboard?view=finance', base_url='https://localhost')
        self.assertEqual(response.status_code, 200)
        self.assertIn(b'This view uses monthly totals.', response.data)
        self.assertEqual(response.headers['Cache-Control'], 'private, no-store')

    def test_production_writes_default_off(self):
        self.login('2',self.passwords['2'])
        with self.client.session_transaction() as state:
            csrf=state['csrf']
        for path in ['/add-patient','/patients/1/actions/visit']:
            self.assertEqual(self.client.post(path,data={'csrf':csrf},base_url='https://localhost').status_code,403)

    def test_history_and_live_actions(self):
        self.login('2',self.passwords['2'])
        with self.client.session_transaction() as state:
            csrf=state['csrf']
        historical=self.client.get('/patients?q=1000591L',base_url='https://localhost')
        self.assertIn(b'14 days',historical.data)
        self.assertIn(b'$1,000.00',historical.data)
        self.assertNotIn(b'Update record',historical.data)
        with closing(Database('BOOTSTRAP_DB_')) as db:
            deploy_dir = Path(__file__).resolve().parents[1]
            allergy_draft = deploy_dir / 'site/migrations/drafts/0002_patient_allergy.sql'
            for sql in allergy_draft.read_text().split(';'):
                if 'CREATE TABLE' in sql:
                    db.execute(sql)
            db.execute((deploy_dir / 'migrations/0003_patient_prescription.sql').read_text())
            db.execute((deploy_dir / 'maintenance/reconcile_patient_prescription.sql').read_text())
            db.execute((deploy_dir / 'migrations/0004_add_patient_blood_type.sql').read_text())
            for number in ("0005_medicine_catalog", "0006_prescription_medicine_id", "0007_prescription_medicine_index"):
                db.execute((deploy_dir / f'migrations/{number}.sql').read_text())
            db.execute("INSERT INTO allergy(name) VALUES ('Test allergen')")
            registration_allergy_id = db.execute("INSERT INTO allergy(name) VALUES ('Registration fixture allergen')").lastrowid
            db.commit()

        origin = 'https://localhost'
        production_grants = {
            ('patient', 'INSERT'), ('patient', 'UPDATE'), ('audit_log', 'INSERT'),
            ('patient_allergy', 'INSERT'), ('visit', 'INSERT'),
        }
        with patch.dict(os.environ, {'KC_PATIENT_REGISTRATION_APPROVED': '1', 'KC_CLINICAL_WRITES_APPROVED': '0'}), \
                patch.object(self.module.records, 'direct_grants', return_value=production_grants):
            form = self.client.get('/add-patient', base_url=origin)
            self.assertIn(b'name="blood_type"', form.data)
            self.assertIn(b'name="allergy_id_1"', form.data)
            created = self.client.post('/add-patient', base_url=origin, data={
                'csrf': csrf, 'first_name': 'Synthetic', 'last_name': 'Action',
                'birthdate': '01/02/1990', 'contact': '09123456789', 'sex': 'Female',
                'blood_type': 'O+', 'allergy_id_1': str(registration_allergy_id),
                'allergy_severity_1': 'Mild', 'allergy_reaction_1': 'Fixture reaction',
            }, follow_redirects=True)
            self.assertIn(b'Record saved', created.data)
            with closing(Database('BOOTSTRAP_DB_')) as db:
                patient = db.execute("SELECT id, blood_type FROM patient WHERE full_name='Synthetic Action'").fetchone()
                pid = patient[0]
                self.assertEqual(patient[1], 'O+')
                allergy = db.execute(
                    'SELECT name, severity, reaction FROM patient_allergy JOIN allergy ON allergy.id=allergy_id WHERE patient_id=%s',
                    (pid,),
                ).fetchone()
                self.assertEqual(tuple(allergy), ('Registration fixture allergen', 'Mild', 'Fixture reaction'))
            for action in ('visit', 'patient_allergy'):
                blocked = self.client.post(f'/patients/{pid}/actions/{action}', base_url=origin, data={'csrf': csrf})
                self.assertEqual(blocked.status_code, 403)

        with patch.object(self.module,'PRODUCTION',False):
            def post(path,**values):
                return self.client.post(path,base_url=origin,data={'csrf':csrf,**values},follow_redirects=True)
            def action(kind,**values): return post(f'/patients/{pid}/actions/{kind}',**values).data
            self.assertIn(b'Record saved',action('visit',department_id=1,visit_date='2025-01-01',diagnosis='Fixture diagnosis'))
            with closing(Database('BOOTSTRAP_DB_')) as db:
                vid=db.execute("SELECT id FROM visit WHERE patient_id=%s",(pid,)).fetchone()[0]
            self.assertIn(b'Record saved',action('treatment',visit_id=vid,name='Fixture procedure',status='Completed'))
            self.assertIn(b'belonging to this patient',action('treatment',visit_id=1,name='Invalid',status='Completed'))
            self.assertIn(b'Record saved',action('appointment',appt_date='2099-01-01',type='Diagnosis',status='Scheduled'))
            self.assertIn(b'Record saved',action('patient_allergy',allergy_id=1,severity='Mild',reaction='Rash'))
            self.assertIn(b'Record saved',action('patient_prescription',medicine='Fixture medicine',dosage='Fixture dose',frequency='Fixture frequency',prescribed_on='2025-01-01'))
            with closing(Database('BOOTSTRAP_DB_')) as db:
                prescription = db.execute(
                    'SELECT medicine, prescribed_on, medicine_type FROM patient_prescription WHERE patient_id=%s',
                    (pid,),
                ).fetchone()
                self.assertEqual(tuple(prescription), ('Fixture medicine', '2025-01-01', None))
                db.execute("INSERT INTO medicine_catalog VALUES ('M01', 'Fixture catalog medicine')")
                db.commit()
            medicines = self.client.get('/api/medicines?type=Antibiotic&page=1', base_url=origin)
            self.assertEqual(medicines.status_code, 200)
            self.assertEqual(medicines.json['items'][0]['medicine_name'], 'Fixture catalog medicine')
            self.assertIn(b'Record saved', action('patient_prescription', medicine_id='M01',
                medicine_type='Antibiotic', dosage='10 mg', frequency='Daily', prescribed_date='2025-01-02'))
            with closing(Database('BOOTSTRAP_DB_')) as db:
                prescription = db.execute(
                    'SELECT medicine, prescribed_on, medicine_type FROM patient_prescription WHERE patient_id=%s AND medicine_id=%s',
                    (pid, 'M01'),
                ).fetchone()
                self.assertEqual(tuple(prescription), ('Fixture catalog medicine', '2025-01-02', 'Antibiotic'))
            self.assertIn(b'$80.00',action('invoice',amount='100',paid='20',issued='2025-01-01'))
            self.assertIn(b'$50.00',action('invoice',amount='0',paid='30',issued='2025-01-02'))
            self.assertIn(b'exceeds the outstanding balance',action('invoice',amount='0',paid='51',issued='2025-01-03'))

    def test_unified_paging_across_sources(self):
        import records
        with closing(Database('BOOTSTRAP_DB_')) as db:
            self.assertFalse(records.master(db,'PT-000001','all',0)[0])
            count=db.execute("SELECT COUNT(*) FROM patient WHERE archived=0 AND "+records.REGISTERED).fetchone()[0]
            rows,_=records.master(db,'','active',count-1)
            self.assertEqual([r['origin'] for r in rows],['live','history'])
            rows,_=records.master(db,'','active',count)
            self.assertEqual(rows[0]['code'],'1000591L')
            self.assertFalse(records.master(db,'1000591L','archived',0)[0])
            self.assertFalse(records.master(db,'%%','all',0)[0])

    def test_denied_audit_rolls_back_creation(self):
        self.login('2',self.passwords['2'])
        with self.client.session_transaction() as state:
            csrf=state['csrf']
        with patch.object(self.module,'PRODUCTION',False), patch.object(self.module,'audit',side_effect=pymysql.OperationalError(1142,'fixture denial')):
            response=self.client.post('/add-patient',base_url='https://localhost',data={
                'csrf':csrf,'first_name':'Rollback','last_name':'Example','birthdate':'01/02/1990',
                'sex':'Female','contact':'09123456789'})
            self.assertIn(b'not saved',response.data)
        with closing(Database('BOOTSTRAP_DB_')) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM patient WHERE full_name='Rollback Example'").fetchone()[0],0)

    def test_guests_cannot_read_patients(self):
        for path in ('/patients', '/patients/1'):
            self.assertEqual(self.client.get(path).status_code, 302)
    
class PrescriptionPermissionsTest(unittest.TestCase):
    def test_prescription_approval_only_enables_prescription_saves(self):
        import records
        grants = {
            ("audit_log", "INSERT"),
            ("patient_prescription", "SELECT"),
            ("patient_prescription", "INSERT"),
            ("visit", "INSERT"),
        }
        with patch.dict(os.environ, {"KC_PRESCRIPTION_WRITES_APPROVED": "1"}), \
                patch.object(records, "production_ready", return_value=False), \
                patch.object(records, "table_available", return_value=True), \
                patch.object(records, "direct_grants", return_value=grants):
            self.assertEqual(records.writable(None, True), {"patient_prescription"})
            self.assertFalse(records.registration_ready(None, True))
            grants.remove(("audit_log", "INSERT"))
            self.assertEqual(records.writable(None, True), set())


class PatientCodeTest(unittest.TestCase):
    def test_retries_then_gives_up(self):
        from unittest.mock import MagicMock, patch
        import records
        db = MagicMock()
        with patch.object(records, "table_available", return_value=True):
            db.execute.return_value.fetchone.side_effect = [(1,), None]
            self.assertRegex(records.new_patient_code(db, 1), r"^[1-9]\d{6}[A-Z]$")
            db.execute.return_value.fetchone.side_effect = [(1,)] * 10
            with self.assertRaises(records.pymysql.DataError):
                records.new_patient_code(db, 1)

if __name__ == '__main__':
    unittest.main()
