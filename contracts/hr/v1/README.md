# Monthly HR workbook, version 1.0

Start with [the blank workbook](fixtures/HR-monthly-template.xlsx). [June 2026](fixtures/HR-2026-06-example.xlsx) is a closed synthetic example. Each file covers one reporting month in PLN.

| Sheet | What HR supplies |
| --- | --- |
| Submission | One row. Enter the department HR, month as text (YYYY-MM), schema version as text (1.0), positive revision number, Draft or Closed status, and PLN. |
| PersonnelCosts | One row per posting or allocated part. Use an opaque unique posting_id, booking date within the month, cost_center_id, cost_category, cost_treatment and signed amount_pln. Use HR- prefixed posting IDs and CC- prefixed cost centers. |
| ControlTotals | One row of independently sourced ledger controls. Enter booking count, net personnel cost, amount included in Production and additional amount. A closed zero-activity month has no posting rows and four zeros. |

Keep headers on row 1 and use the exact column names in the template. Use literal cell values, real Excel dates or ISO dates (YYYY-MM-DD), and numbers with at most two decimal places. Positive amounts increase cost. Enter corrections as negative postings with new IDs. Submit aggregated costs by cost center. Keep employee names, identifiers and individual pay details out of workbooks, blob names and evidence IDs.

Use Salary, EmployerContributions, Benefits, Bonus or OtherPersonnel. Use IncludedInProduction for costs already recorded in Production and Additional for the remainder. For a mixed posting, split the two portions into independently identified rows before submitting. HR owns this classification. The receiving agent can check arithmetic but cannot infer overlap from a cost center.

For the example, four postings total PLN 4,150.25. PLN 2,500.00 is already in Production. The additional PLN 1,650.25 comprises office salary of PLN 1,500.00 and net benefits of PLN 150.25. Finance should carry only the additional amount into combined costs. Keep capital investment separate.

The supervisor supplies the chosen immutable blob version for each closed month in the reporting and comparison windows. Overlapping windows share one submission per month. Across the run each posting ID must be unique. For a replacement submission use a higher revision and pin the replacement blob version.

[Workbook schemas](workbooks.schema.json) specify the three worksheets. [Handoff schemas](handoffs.schema.json) define HRInput and HROutput. Each output row groups by month, cost center and category and includes the three signed amounts and source blob, version, sheet and posting ID for each contributing row. Zero-activity months yield no groups. There is no product allocation in this contract. The existing sales and production contracts remain at contracts/v1.

## Three-department financial editions

[Finance handoffs](finance.schema.json) extend the legacy Finance input with a required HR handoff. The output declares the participating departments as Sales, Production and HR. Two-department editions retain the original shape. Resolve the legacy and HR schema URNs against contracts/v1/handoffs.schema.json and contracts/hr/v1/handoffs.schema.json respectively.

For each window, personnel_cost_pln is the full signed HR cost. It equals included_in_production_pln plus additional_personnel_cost_pln. combined_cost_pln is production_cost_pln plus additional_personnel_cost_pln. Investments are reported separately. HR never changes product unit costs. The HR classification comes from the reconciled workbook.

Metric IDs follow the existing period, comparison, delta and change_pct conventions. HR detail uses hr/<month>/<cost center>/<category>/<measure>. Each emitted value cites the underlying postings. For a three-department edition a window with no postings for an additive cost measure contributes zero. There are no synthetic evidence rows for an empty window. An edition without HR has no personnel-cost section.
