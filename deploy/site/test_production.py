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
            connection.commit()

    def setUp(self):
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
        self.assertEqual(self.login('2', self.passwords['2']).status_code, 302)
        self.assertEqual(self.client.get('/dashboard', base_url='https://localhost').status_code, 200)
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
            self.assertIn(b'Admin Power BI Report',
                          self.client.get('/dashboard', base_url='https://localhost').data)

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
        for view in ('overview', 'finance', 'operations', 'inventory', 'treatment'):
            self.assertEqual(self.client.get('/dashboard?view='+view, base_url='https://localhost').status_code, 200)

    def test_dashboard_uses_warehouse_filters_and_tab_specific_dates(self):
        self.login('1', self.passwords['1'])
        def page(query):
            response = self.client.get('/dashboard' + query, base_url='https://localhost')
            self.assertEqual(response.status_code, 200)
            return response.get_data(as_text=True)

        overview = page('')
        self.assertIn('<option selected>2025</option>', overview)
        self.assertIn('Visits<b>127</b>', overview)
        self.assertIn('2.5 hrs', overview)
        self.assertIn('10.0%', overview)
        self.assertIn('Fixture Diagnosis', overview)
        self.assertIn('Fixture Department', page('?view=operations&dept=12'))
        self.assertIn('No records match', page('?year=2025&month=12'))
        self.assertIn('Fixture Treatment', page('?view=treatment'))
        finance = page('?view=finance')
        self.assertIn('<option selected>2026</option>', finance)
        self.assertIn('$250.00', finance)
        self.assertIn('Fixture Vendor', finance)
        self.assertIn('$128.00', finance)
        inventory = page('?view=inventory')
        self.assertIn('SKU-001', inventory)
        self.assertIn('<td>103.0</td>', inventory)
        self.assertIn('<td>52.0</td>', page('?view=inventory&month=1'))
        self.assertIn('No records match', page('?view=inventory&year=2026'))

    def test_authorized_patient_create_persists(self):
        self.login('2', self.passwords['2'])
        with self.client.session_transaction() as state:
            csrf = state['csrf']
        response = self.client.post('/add-patient', base_url='https://localhost', data={
            'csrf': csrf, 'first_name': 'Synthetic', 'middle_name': 'Integration', 'last_name': 'Patient', 'sex': 'Female',
            'birthdate': '01/02/1990', 'contact': '09123456789', 'insurance': 'None'})
        self.assertEqual(response.status_code, 302)
        with closing(Database('BOOTSTRAP_DB_')) as connection:
            row = connection.execute('SELECT code FROM patient WHERE full_name=%s', ('Synthetic Integration Patient',)).fetchone()
            self.assertIsNotNone(row)
            self.assertTrue(row[0].startswith('PT-'))
        found = self.client.get('/patients?q=Synthetic+Integration', base_url='https://localhost')
        self.assertIn(b'Synthetic Integration Patient', found.data)
        self.assertIn(b'Synthetic Integration Patient', self.client.get(response.location, base_url='https://localhost').data)
        self.assertIn(b'No patients match', self.client.get('/patients?q=%25%25', base_url='https://localhost').data)

    def test_allergies_before_and_after_draft_migration(self):
        self.login('2', self.passwords['2'])
        def post(last, **extra):
            with self.client.session_transaction() as state:
                csrf = state['csrf']
            return self.client.post('/add-patient', base_url='https://localhost', data={
                'csrf': csrf, 'first_name': 'Allergy', 'last_name': last, 'sex': 'Male',
                'birthdate': '01/02/1991', 'contact': '09123456789', **extra})
        one = {'allergy_name_1': 'Penicillin', 'allergy_severity_1': 'Severe'}
        self.assertIn(b'Nothing was saved', post('Early', **one).data)
        sql = Path(__file__).with_name('migrations') / 'drafts' / '0002_patient_allergy.sql'
        with closing(Database('BOOTSTRAP_DB_')) as db:
            for statement in sql.read_text().split(';'):
                if 'CREATE TABLE' in statement:
                    db.execute(statement)
        try:
            response = post('Saved', **one)
            self.assertEqual(response.status_code, 302)
            self.assertIn(b'Penicillin: Severe', self.client.get(response.location, base_url='https://localhost').data)
            self.assertEqual(post('Twice', **one, allergy_name_2='penicillin', allergy_severity_2='Mild').status_code, 200)
            self.assertEqual(post('Accent', **one, allergy_name_2='Pénicillin', allergy_severity_2='Mild').status_code, 200)
            self.assertEqual(post('Bad', allergy_name_1='Latex', allergy_severity_1='Huge').status_code, 200)
            with closing(Database('BOOTSTRAP_DB_')) as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM patient WHERE full_name IN "
                    "('Allergy Early','Allergy Twice','Allergy Accent','Allergy Bad')").fetchone()[0], 0)
        finally:
            with closing(Database('BOOTSTRAP_DB_')) as db:
                db.execute('DROP TABLE patient_allergy')
                db.execute('DROP TABLE allergy')

    def test_guests_cannot_read_patients(self):
        for path in ('/patients', '/patients/1'):
            self.assertEqual(self.client.get(path).status_code, 302)


if __name__ == '__main__':
    unittest.main()
