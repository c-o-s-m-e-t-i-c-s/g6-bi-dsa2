"""Presentation-only formatting; never use formatted strings in SQL or form inputs."""
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation, localcontext

MISSING = '—'


def rounded(value, places=2):
    try:
        number = Decimal(str(value))
        if not number.is_finite():
            return None
        with localcontext() as ctx:
            ctx.prec = max(28, len(number.as_tuple().digits), number.adjusted() + places + 2)
            return number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
    except (InvalidOperation, ValueError, TypeError):
        return None


def money(value):
    n = rounded(value)
    return MISSING if n is None else f'${n:,.2f}'


def format_number(value):
    n = rounded(value)
    return MISSING if n is None else f'{n:,.2f}'.rstrip('0').rstrip('.')


def format_percent(value):
    """Input is already in percentage points (14.3 means 14.3%)."""
    n = rounded(value)
    return MISSING if n is None else f'{n:,.2f}%'


def format_date(value):
    if isinstance(value, (date, datetime)):
        return value.strftime('%b %d, %Y')
    try:
        raw = str(value)
        parsed = datetime.strptime(raw, '%Y%m%d') if len(raw) == 8 and raw.isdigit() else datetime.fromisoformat(raw)
        return parsed.strftime('%b %d, %Y')
    except (ValueError, TypeError):
        return MISSING


def format_month(value):
    try:
        raw = str(value)
        if len(raw) != 6 or not raw.isdigit():
            return MISSING
        return datetime.strptime(raw, '%Y%m').strftime('%b %Y')
    except (ValueError, TypeError):
        return MISSING


def report_cell(value, column):
    if value is None:
        return MISSING
    if column in {'Amount', 'Outflow', 'Owed', 'Clinical billing', 'Medicine billing', 'Billed', 'Paid', 'Total billed revenue', 'Payment revenue'}:
        return money(value)
    if column in {'Date', 'Due date', 'Policy ends'}:
        return format_date(value)
    if column == 'Month':
        return format_month(value)
    if column == 'Completion (%)':
        return format_percent(value)
    if column in {'Visits', 'Distinct patients', 'Appointments', 'Treatments', 'Prescriptions', 'SKUs', 'Stock', 'Reorder at'}:
        return format_number(value)
    return value


def register_filters(app):
    from chart_utils import build_chart
    app.jinja_env.globals["build_chart"] = build_chart
    app.jinja_env.filters.update(money=money, display_date=format_date,
        display_month=format_month, display_number=format_number,
        display_percent=format_percent, report_cell=report_cell)
