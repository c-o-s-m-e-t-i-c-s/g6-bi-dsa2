import unittest
from decimal import Decimal
from datetime import date
from formatters import money, format_date, format_month, format_number, format_percent, report_cell

class FormatterTests(unittest.TestCase):
    def test_money(self):
        self.assertEqual(money(Decimal('3692941.666666665')), '$3,692,941.67')
        self.assertEqual(money(Decimal('1.005')), '$1.01')
        self.assertEqual(money(0), '$0.00')
        self.assertEqual(money(None), '—')
        self.assertEqual(money('NaN'), '—')
    def test_dates(self):
        for v in (20251128, '2025-11-28', date(2025,11,28)):
            self.assertEqual(format_date(v), 'Nov 28, 2025')
        self.assertEqual(format_date(20250230), '—')
        self.assertEqual(format_month(202401), 'Jan 2024')
    def test_numbers(self):
        self.assertEqual(format_number(260225), '260,225')
        self.assertEqual(format_percent(14.3), '14.30%')
        self.assertEqual(report_cell('000123', 'ID'), '000123')
        self.assertEqual(report_cell(Decimal('1.005'), 'Owed'), '$1.01')

if __name__ == '__main__':
    unittest.main()
