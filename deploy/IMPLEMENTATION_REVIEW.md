# Kacchan Care Hospital implementation review

Compared the supplied Flask application with the Admin and Staff report templates and their PDF exports.

| Area | Supplied app | Updated app |
| --- | --- | --- |
| Access | Staff could open Overview, Operations and Treatment. Both roles landed on the dashboard. | Admin opens Finance. Staff opens Patients. Direct Admin requests enforce the role. |
| Finance | Monthly rollups omitted medicine billing and distinct incomplete supplies. | Clinical and medicine billing series, all payment revenue, distinct incomplete supplies, top vendor outflow and latest incomplete installments. |
| Inventory | Latest monthly snapshots showed stock without a reorder point. | Stock at the latest inventory date, 30% of average closing stock rounded to a whole unit, status counts and paginated tracker. |
| Operational | Monthly patient counts could count a returning patient twice in a date range. | Distinct patient and visit counts over the selected dates, waiting time, length of stay, cancellation rate and appointment breakdowns. |
| Treatment | A fixed list collapsed Declined, Not Tolerated and Planned into Other. | Statuses come from the warehouse. Age outcomes, monthly volume and completion, prescription counts and completion-rate differences use the report model. |
| Staff records | Registration, operational list and a separate limited detail page. | Searchable two-source master list, side-by-side details, source-specific balances and appointment countdowns, and six audited operational entry forms. |
| Database changes | Baseline plus draft 0002. | Adds draft 0003 for operational prescriptions. Database migrations are separate from application startup. |

## Reconciliation

Use the same date range and warehouse import when comparing the app with Power BI.
Empty date inputs include the full history. The Finance PDF shows March 13, 2024 through December 10, 2025.
The PDF values are reference snapshots. They are never used as substitute data.

The incomplete-payment numerator counts distinct supply IDs with an incomplete vendor payment.
The denominator counts all distinct supply IDs under the same date filter. Total billed revenue includes medicine billing.
Historical patient payable uses clinical bill amounts minus payments marked Paid, floored at zero, as defined by the Staff model.

The age groups use the current database year to evaluate the model's TODAY-based age-band expression.
An older Power BI refresh can therefore place a patient in a different band. The cancellation measure follows the Admin DAX
status labels Cancelled and No-show. A warehouse label spelled No show is displayed separately in the status chart.
The inventory status count evaluates the full history to match the calculated column. The stock tracker uses the selected dates.

## Verification scope

The integration suite runs against a freshly initialized MySQL 8 database with synthetic operational records
and a warehouse fixture using columns from the supplied templates. It exercises role access, DAX-derived fixture
results, search, pagination across both sources, six record-entry workflows, cross-patient visit rejection,
overpayment rejection, transaction rollback and default production write denial. Full-import performance,
production TLS, actual RDS grants and live KPI reconciliation require the deployed environment.
