"""Read-only reports. All date predicates operate on integer warehouse date keys."""

from datetime import date
from performance import measure

AGE = """CASE WHEN YEAR(CURRENT_DATE)-YEAR(p.date_of_birth)<=12 THEN 'Child 0-12'
 WHEN YEAR(CURRENT_DATE)-YEAR(p.date_of_birth)<=17 THEN 'Teen 13-17'
 WHEN YEAR(CURRENT_DATE)-YEAR(p.date_of_birth)<=39 THEN 'Adult 18-39'
 WHEN YEAR(CURRENT_DATE)-YEAR(p.date_of_birth)<=59 THEN 'Age 40-59' ELSE 'Senior 60+' END"""
STATUS = " JOIN dim_treatment_status USING(treatment_status_key)"
VENDOR = " FROM fact_vendor_payment JOIN dim_vendor_payment_status USING(vendor_payment_status_key)"
STOCK = """WITH snapshots AS (
 SELECT inventory_key, ingestion_date_key, closing_qty,
 MAX(ingestion_date_key) OVER(PARTITION BY inventory_key) latest
 FROM fact_inventory WHERE ingestion_date_key BETWEEN %s AND %s
), amounts AS (
 SELECT inventory_key, GREATEST(0,SUM(CASE WHEN ingestion_date_key=latest THEN closing_qty END)) stock,
 ROUND(GREATEST(AVG(closing_qty)*0.30,0)) threshold_qty FROM snapshots GROUP BY inventory_key
), classified AS (
 SELECT material_sku,stock,threshold_qty,IF(stock<=threshold_qty,'Reorder','OK') state
 FROM amounts JOIN dim_inventory USING(inventory_key) WHERE stock IS NOT NULL
) """
PAYABLE = """WITH terms AS (
 SELECT v.*, DENSE_RANK() OVER(PARTITION BY supply_id ORDER BY term_no DESC) position_no
 FROM fact_vendor_payment v JOIN dim_vendor_payment_status USING(vendor_payment_status_key)
 WHERE vendor_payment_status_code=1 AND payment_date_key BETWEEN %s AND %s
) """


def report(db, view, start, end, page):
    bounds = tuple(int(d.strftime("%Y%m%d")) for d in (start, end))
    cards, panels = [], []

    def rows(sql, args=bounds, label="SQL query"):
        with measure(f"{view}: {label}"):
            return [tuple(r) for r in db.execute(sql, args)]

    def card(title, sql, fmt="number"):
        value = rows(sql, label=title)[0][0]
        cards.append((title, value, fmt))


    def panel(title, columns, sql, kind="table", args=bounds):
        panels.append(
            (title, columns, rows(sql, args, label=title), kind)
    )

    def trend(title, table, key, amount):
        panel(
            title,
            ("Month", "Amount"),
            f"SELECT {key} DIV 100,SUM({amount}) FROM {table} WHERE {key} BETWEEN %s AND %s GROUP BY 1 ORDER BY 1",
            "line",
        )

    paged = (*bounds, 101, (page - 1) * 100)
    if view == "finance":
        bill = "SELECT SUM(bill_amt) amount FROM fact_billing WHERE bill_date_key BETWEEN %s AND %s"
        med = "SELECT SUM(medbill_amt) amount FROM fact_medbill WHERE medbill_date_key BETWEEN %s AND %s"
        cards.append(
            (
                "Total billed revenue",
                rows(
                    "SELECT SUM(amount) FROM (" + bill + " UNION ALL " + med + ") b",
                    bounds * 2,
                )[0][0],
                "money",
            )
        )
        card(
            "Total payment revenue",
            "SELECT SUM(payment_amount) FROM fact_payment WHERE payment_date_key BETWEEN %s AND %s",
            "money",
        )
        card(
            "Incomplete payments",
            "SELECT COALESCE(100*COUNT(DISTINCT CASE WHEN vendor_payment_status_code=1 THEN supply_id END)/NULLIF(COUNT(DISTINCT supply_id),0),0)"
            + VENDOR
            + " WHERE payment_date_key BETWEEN %s AND %s",
            "percent",
        )
        card(
            "Total vendors payable",
            PAYABLE
            + "SELECT COALESCE(ROUND(SUM(payment_due),2),0) FROM terms WHERE position_no=1",
            "money",
        )
        panel(
            "Top vendor outflow",
            ("Vendor", "Outflow"),
            "SELECT vendor_name,SUM(vendor_payment_amt) total FROM fact_vendor_payment JOIN dim_vendor USING(vendor_key) WHERE payment_date_key BETWEEN %s AND %s GROUP BY vendor_name ORDER BY total DESC,vendor_name LIMIT 10",
            "bar",
        )
        panel(
            "Total billed revenue vs. payment revenue",
            ("Month", "Total billed revenue", "Payment revenue"),
            """SELECT period, SUM(billed), SUM(paid) FROM (
              SELECT bill_date_key DIV 100 period, SUM(bill_amt) billed, 0 paid
              FROM fact_billing WHERE bill_date_key BETWEEN %s AND %s GROUP BY 1
              UNION ALL SELECT medbill_date_key DIV 100, SUM(medbill_amt), 0
              FROM fact_medbill WHERE medbill_date_key BETWEEN %s AND %s GROUP BY 1
              UNION ALL SELECT payment_date_key DIV 100, 0, SUM(payment_amount)
              FROM fact_payment WHERE payment_date_key BETWEEN %s AND %s GROUP BY 1
            ) monthly GROUP BY period ORDER BY period""",
            "lines", bounds * 3,
        )
        panel(
            "Vendor payable tracker",
            ("Vendor", "Due date", "Status", "Owed"),
            PAYABLE.replace(
                "PARTITION BY supply_id", "PARTITION BY vendor_key,supply_id"
            )
            + "SELECT vendor_name,MAX(payment_date_key),'Incomplete',ROUND(SUM(IF(position_no=1,payment_due,0)),2) FROM terms JOIN dim_vendor USING(vendor_key) GROUP BY vendor_name ORDER BY vendor_name LIMIT %s OFFSET %s",
            "paged",
            paged,
        )
        panel(
            "Billed revenue",
            ("Month", "Clinical billing", "Medicine billing"),
            """SELECT period,SUM(clinical),SUM(medicine) FROM (
          SELECT bill_date_key DIV 100 period,SUM(bill_amt) clinical,0 medicine FROM fact_billing WHERE bill_date_key BETWEEN %s AND %s GROUP BY 1
          UNION ALL SELECT medbill_date_key DIV 100,0,SUM(medbill_amt) FROM fact_medbill WHERE medbill_date_key BETWEEN %s AND %s GROUP BY 1
        ) monthly GROUP BY period ORDER BY period""",
            "lines",
            bounds * 2,
        )
    elif view == "inventory":
        panel(
            "Count by stock status (full history)",
            ("Status", "SKUs"),
            STOCK.replace(" WHERE ingestion_date_key BETWEEN %s AND %s", "")
            + "SELECT state,COUNT(*) FROM classified GROUP BY state ORDER BY state",
            "bar",
            (),
        )
        panel(
            "Inventory stock tracker",
            ("Material SKU", "Stock", "Reorder at", "Stock status"),
            STOCK + "SELECT * FROM classified ORDER BY material_sku LIMIT %s OFFSET %s",
            "paged",
            paged,
        )
    elif view == "operations":
        visits = " FROM fact_visit v JOIN dim_patient p USING(patient_key) WHERE visit_date_key BETWEEN %s AND %s"
        appt = " FROM fact_appointment JOIN dim_appointment_status USING(appointment_status_key) WHERE appointment_date_key BETWEEN %s AND %s"
        visits_total, stay = rows(
            "SELECT COUNT(DISTINCT visit_ref_no),"
            "AVG((FLOOR(TO_SECONDS(visit_exit)/60)-FLOOR(TO_SECONDS(visit_entry)/60))/60) "
            "FROM fact_visit WHERE visit_date_key BETWEEN %s AND %s"
        )[0]
        cards.extend([("Total patient visits", visits_total, "number"),
                      ("Average length of stay (hours)", stay, "number")])
        card(
            "Cancellation and no-show rate",
            "SELECT COALESCE(100*AVG(appointment_status_desc IN ('Cancelled','No-show')),0)"
            + appt,
            "percent",
        )
        cards.append(
            (
                "Average waiting time (minutes)",
                rows(
                    """SELECT AVG(ABS(TIME_TO_SEC(TIME(v.visit_entry)) - TIME_TO_SEC(a.appt)) / 60)
         FROM fact_visit v
         INNER JOIN (
             SELECT patient_key, appointment_date_key, MIN(appointment_time) AS appt
             FROM fact_appointment
             WHERE appointment_date_key BETWEEN %s AND %s
             GROUP BY patient_key, appointment_date_key
             HAVING COUNT(DISTINCT appointment_time) = 1
         ) a ON a.patient_key = v.patient_key AND a.appointment_date_key = v.visit_date_key
         WHERE v.visit_date_key BETWEEN %s AND %s""",
                    bounds * 2,
                )[0][0],
                "number",
            )
        )
        panel(
            "Monthly patient visits",
            ("Month", "Visits"),
            "SELECT visit_date_key DIV 100,COUNT(DISTINCT visit_ref_no) FROM fact_visit WHERE visit_date_key BETWEEN %s AND %s GROUP BY 1 ORDER BY 1",
            "line",
        )
        for title, label in [
            ("Patients by age group", AGE),
            ("Patients by sex", "gender_desc"),
        ]:
            panel(
                title,
                ("Group", "Distinct patients"),
                "SELECT "
                + label
                + ",COUNT(DISTINCT v.patient_key)"
                + visits
                + " GROUP BY 1 ORDER BY 2 DESC",
                "bar",
            )
        panel(
            "Appointments by status",
            ("Status", "Appointments"),
            "SELECT appointment_status_desc,COUNT(*)"
            + appt
            + " GROUP BY 1 ORDER BY 2 DESC",
            "bar",
        )
        panel(
            "Appointments by type",
            ("Type", "Appointments"),
            "SELECT appointment_type_desc,COUNT(*) FROM fact_appointment JOIN dim_appointment_type USING(appointment_type_key) WHERE appointment_date_key BETWEEN %s AND %s GROUP BY 1 ORDER BY 2 DESC",
            "bar",
        )
    else:
        source = " FROM fact_treatment" + STATUS
        period = " WHERE treatment_date_key BETWEEN %s AND %s"
        total, completed, failed = rows(
            "SELECT COUNT(*),COALESCE(100*AVG(treatment_status_desc='Completed'),0),"
            "COALESCE(100*AVG(treatment_status_desc='Failed'),0)" + source + period
        )[0]
        cards.extend([("Total treatments", total, "number"),
                      ("Treatment completion rate", completed, "percent"),
                      ("Treatment failure rate", failed, "percent")])
        total_visits = rows(
            "SELECT COUNT(DISTINCT visit_ref_no) FROM fact_visit WHERE visit_date_key BETWEEN %s AND %s"
        )[0][0]
        cards.append(
            (
                "Average treatments per visit",
                cards[0][1] / total_visits if total_visits else 0,
                "number",
            )
        )
        panel(
            "Treatment outcomes by age",
            ("Age group", "Status", "Treatments"),
            "SELECT "
            + AGE
            + ",treatment_status_desc,COUNT(*)"
            + source
            + " JOIN dim_patient p USING(patient_key)"
            + period
            + " GROUP BY 1,2 ORDER BY 1,2",
            "stack",
        )
        panel(
            "Top 10 most prescribed medicines",
            ("Medicine type", "Prescriptions"),
            "SELECT type_desc,COUNT(*) total FROM fact_treatment_medicine JOIN dim_medicine USING(medicine_key) WHERE visit_date_key BETWEEN %s AND %s GROUP BY type_desc ORDER BY total DESC,type_desc LIMIT 10",
            "bar",
        )
        panel(
            "Monthly treatment volume vs. completion rate",
            ("Month", "Treatments", "Completion (%)"),
            "SELECT treatment_date_key DIV 100,COUNT(*),ROUND(100*AVG(treatment_status_desc='Completed'),2)"
            + source
            + period
            + " GROUP BY 1 ORDER BY 1",
            "combo",
        )
        panel(
            "Treatments by completion",
            ("Treatment type", "Status", "Completion rate vs. average"),
            """WITH counts AS (
          SELECT treatment_type_desc typ,treatment_status_desc stat,COUNT(*) n"""
            + source
            + " JOIN dim_treatment_type USING(treatment_type_key)"
            + period
            + """ GROUP BY 1,2
        ), rates AS (SELECT typ,stat,n,SUM(IF(stat='Completed',n,0)) OVER(PARTITION BY typ) completed,
          SUM(n) OVER(PARTITION BY stat) status_total,SUM(IF(stat='Completed',n,0)) OVER() all_completed FROM counts)
          SELECT typ,stat,completed/n-all_completed/status_total FROM rates ORDER BY typ,stat""",
            "diverging",
        )
    more = any(kind == "paged" and len(values) > 100 for _, _, values, kind in panels)
    return (
        cards,
        [(t, c, v[:100] if k == "paged" else v, k) for t, c, v, k in panels],
        more,
    )