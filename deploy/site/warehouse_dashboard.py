"""Read the monthly dashboard aggregates for the imported KC Hospital warehouse."""

from datetime import date

TABLE = 'kc_dashboard_rollup'
COLUMNS = 'metric, period, department_id, label, detail, quantity, observations, secondary_amount'
AGE_GROUPS = ('Child 0-12', 'Teen 13-17', 'Adult 18-39', 'Age 40-59', 'Senior 60+')
TREATMENT_STATUSES = ('Completed', 'Partially Completed', 'On Hold', 'Failed', 'Other')
PAGE_SIZE = 100


def dashboard_data(connection, filters, view):
    years = [row[0] for row in connection.execute(
        f'SELECT DISTINCT period DIV 100 FROM {TABLE} WHERE period > 0 ORDER BY 1 DESC'
    )]
    year = filters.get('year', '')
    if not (len(year) == 4 and year.isascii() and year.isdigit() and 1900 <= int(year) <= 2099):
        metric = {'finance': 'billing', 'inventory': 'inventory'}.get(view, 'visits')
        latest = connection.execute(
            f'SELECT MAX(period) DIV 100 FROM {TABLE} WHERE metric = %s', (metric,)
        ).fetchone()[0]
        year = str(latest or (years[0] if years else date.today().year))
    if int(year) not in years:
        years = sorted([int(year), *years], reverse=True)

    month = filters.get('month', 'All')
    if month not in {str(value) for value in range(1, 13)}:
        month = 'All'

    departments = connection.execute(
        f"SELECT department_id AS id, label AS name FROM {TABLE} "
        "WHERE metric = 'department' ORDER BY label"
    ).fetchall()
    department = filters.get('dept', 'All')
    if department not in {str(row['id']) for row in departments}:
        department = 'All'

    period_start = int(year) * 100 + (1 if month == 'All' else int(month))
    period_end = int(year) * 100 + (12 if month == 'All' else int(month))
    period_condition = 'period BETWEEN %s AND %s'
    department_condition = period_condition
    period_args = [period_start, period_end]
    department_args = period_args
    if department != 'All':
        department_condition += ' AND department_id = %s'
        department_args = [*period_args, int(department)]

    data = dict(view=view, year=year, years=years, month=month, dept=department, depts=departments)
    if view in ('overview', 'operations', 'treatment'):
        rows = connection.execute(
            f"SELECT period %% 100 AS month, SUM(quantity) FROM {TABLE} "
            "WHERE metric = 'visits' AND " + department_condition + " GROUP BY month ORDER BY month",
            department_args,
        ).fetchall()
        data['trend'] = [(f'{row[0]:02d}', int(row[1])) for row in rows]
        data['visits'] = sum(count for _, count in data['trend'])
        data['comp'], data['treat'] = treatments(connection, department_condition, department_args)
        data['has_data'] = bool(data['visits'])
        total = sum(sum(c) for _, c in data['treat'])
        data['treatments'] = total
        data['failed'] = round(100 * sum(c[TREATMENT_STATUSES.index('Failed')] for _, c in data['treat']) / total, 1) if total else None

    if view in ('overview', 'operations'):
        stats = connection.execute(
            f"SELECT SUM(quantity), SUM(observations) FROM {TABLE} "
            "WHERE metric = 'stay_seconds' AND " + department_condition, department_args,
        ).fetchone()
        data['los'] = round(stats[0] / stats[1] / 3600, 1) if stats[1] else None

        def groups(metric):
            return connection.execute(
                f'SELECT label, SUM(quantity) AS total FROM {TABLE} '
                'WHERE metric = %s AND ' + department_condition + ' GROUP BY label ORDER BY total DESC, label',
                [metric, *department_args],
            ).fetchall()

        data['sex'] = {label: int(count) for label, count in groups('gender')}
        data['dx'] = [(label, int(count)) for label, count in groups('diagnosis')]
        age_counts = {label: int(count) for label, count in groups('age')}
        data['ages'] = [(label, age_counts.get(label, 0)) for label in AGE_GROUPS]
        data['distinct'] = {}
        for metric in ('gender_patients', 'age_patients'):
            data['distinct'][metric] = connection.execute(
                f'SELECT period %% 100 AS month, label, quantity FROM {TABLE} WHERE metric = %s AND '
                + period_condition + ' AND department_id = %s ORDER BY period, label',
                [metric, *period_args, -999999 if department == 'All' else int(department)]).fetchall()
        data['byDept'] = [(label, int(count)) for label, count in groups('visits')]

        appointments = connection.execute(
            f'SELECT label, detail, SUM(quantity) FROM {TABLE} '
            "WHERE metric = 'appointments' AND " + department_condition + ' GROUP BY label, detail',
            department_args,
        )
        types = {}
        statuses = {}
        for label, status, count in appointments:
            types[label] = types.get(label, 0) + int(count)
            statuses[status] = statuses.get(status, 0) + int(count)
        all_appointments = sum(statuses.values())
        missing = statuses.get('Cancelled', 0) + statuses.get('No show', 0)
        data['noshow'] = round(100 * missing / all_appointments, 1) if all_appointments else None
        data['appt'] = types
        data['astat'] = sorted(statuses.items(), key=lambda item: (-item[1], item[0]))
        data['has_data'] = data['has_data'] or bool(all_appointments)

    if view in ('overview', 'operations', 'finance'):
        finance = connection.execute(
            f"SELECT metric, SUM(quantity) FROM {TABLE} WHERE "
            f"(metric = 'receivable' AND {period_condition}) OR (metric = 'vendor' AND period = 0) "
            'GROUP BY metric', period_args,
        )
        totals = dict(tuple(row) for row in finance)
        data['ar'] = totals.get('receivable', 0)
        data['ap'] = totals.get('vendor', 0)

    if view == 'finance':
        monthly = connection.execute(
            f"SELECT period %% 100, SUM(quantity) FROM {TABLE} WHERE metric = 'billing' AND "
            + period_condition + ' GROUP BY period ORDER BY period', period_args,
        )
        data['monthly'] = [(f'{month:02d}', round(amount, 2)) for month, amount in monthly]
        data['vendors'] = connection.execute(
            f"SELECT label AS vendor, secondary_amount AS billed, quantity AS outstanding "
            f"FROM {TABLE} WHERE metric = 'vendor' AND period = 0 ORDER BY quantity DESC, label "
            'LIMIT %s OFFSET %s', page_args(data, filters),
        ).fetchall()
        data['vendors'] = finish_page(data, data['vendors'])
        data['has_data'] = bool(data['monthly'] or data['vendors'] or data['page'] > 1)

    if view == 'inventory':
        # Each monthly row is the latest measurement that month. Select the latest
        # one in the requested time range for each SKU before paging the table.
        stocks = connection.execute(
            f"SELECT label AS name, detail AS category, quantity AS stock FROM ("
            f"SELECT label, detail, quantity, ROW_NUMBER() OVER (PARTITION BY label ORDER BY period DESC) AS position "
            f"FROM {TABLE} WHERE metric = 'inventory' AND {period_condition}"
            ') AS snapshots WHERE position = 1 ORDER BY label LIMIT %s OFFSET %s',
            [*period_args, *page_args(data, filters)],
        ).fetchall()
        data['supplies'] = finish_page(data, stocks)
        data['has_data'] = bool(data['supplies'] or data['page'] > 1)

    return data


def treatments(connection, condition, parameters):
    rows = connection.execute(
        f'SELECT label, detail, SUM(quantity) FROM {TABLE} WHERE '
        "metric = 'treatment' AND " + condition + ' GROUP BY label, detail',
        parameters,
    )
    totals = {}
    completed = 0
    observed = 0
    for label, status, count in rows:
        count = int(count)
        observed += count
        completed += count if status == 'Completed' else 0
        status = status if status in TREATMENT_STATUSES else 'Other'
        counts = totals.setdefault(label, [0] * len(TREATMENT_STATUSES))
        counts[TREATMENT_STATUSES.index(status)] += count
    series = sorted(totals.items(), key=lambda item: (-sum(item[1]), item[0]))
    return (round(100 * completed / observed, 1) if observed else None), series


def page_args(data, filters):
    page = filters.get('page', '1')
    data['page'] = max(1, int(page)) if len(page) <= 4 and page.isascii() and page.isdigit() else 1
    return PAGE_SIZE + 1, (data['page'] - 1) * PAGE_SIZE


def finish_page(data, rows):
    data['has_next'] = len(rows) > PAGE_SIZE
    return rows[:PAGE_SIZE]
