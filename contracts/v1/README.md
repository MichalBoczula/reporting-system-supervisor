# Board reporting contracts v1

The supervisor owns the versioned exchange schemas and integrated reference pack. Sales owns the semantics of SalesLines and SalesControlTotals. Production owns ProductionBatches, Investments and ProductionControlTotals. Finance owns the metric definitions and evidence mapping. The API repository owns the HTTP contract in `contracts/v1/openapi.json`.

## Reading a submission

Each closed workbook covers one department and calendar month. Read row 1 as column names, IDs as text and blank nullable cells as null. Normalize native Excel dates to ISO dates before validating rows against the named definition in workbooks.schema.json. Money is PLN net of VAT, rounded to grosze. A workbook has one Submission row and one ControlTotals row. Sales uses SalesLines. Production uses ProductionBatches and Investments. BusinessNotes is optional. Products lives in a separate reference workbook. Empty fact sheets retain their headers.

Validate unique row IDs per sheet across the selected edition and product IDs against Products. Booking, batch, note and investment dates must fall within the submission month. Returns can refer to an invoice line in an earlier period. Signed line revenue equals quantity × unit price minus the signed line discount. A product investment references a product. Plant investment is reported once at plant level. The department's ControlTotals must reconcile before the supervisor advances.

The run pins each blob version and selects exactly one closed revision per department and required month. A later correction increments the submission revision, preserves the original and forces recomputation of affected outputs. A closed workbook with zero activity is complete. A missing or draft workbook blocks the run. Never substitute zeros for an absent submission.

## Financial and document handoffs

Use the named definitions in handoffs.schema.json. Validate each payload against its specific definition. Aggregate by product and month before a full outer join. Retain one-sided products. Periods are inclusive and ordered. Divide total cost by good units and report an undefined ratio as null. A finding references metric IDs from the same run and includes source evidence. Each evidence record identifies a blob version, sheet and source row. Require corroborating evidence for causal claims. A published edition owns verified XLSX and PPTX blob references and their SHA-256 digests.

## Reference pack

Unzip fixtures/h1-reference.zip. Use the complete manifest for H1 2026 versus H1 2025. The missing-june-sales manifest references the same input library but omits exactly the June 2026 Sales workbook. Both Februaries are closed with zero activity. P-1002 has production only in May 2026.

The independent oracle is fixtures/expected.json. In 2025 five active months each sold eight units at PLN 200 and produced ten units at PLN 100 each. In 2026 the four active months before June each sold ten at PLN 200 and produced ten at PLN 100 each. May adds three production-only units costing PLN 120 in total. June contributes 13 net units, PLN 2,510 revenue, 150 good units and PLN 14,500 production cost. June investment comprises PLN 18,000 direct and PLN 65,000 shared. The H1 revenue change is PLN 2,510. Inventory and cost of goods sold are outside these inputs.

Run the fixture and schema check from the repository root:

```sh
uv run --isolated --no-project --with openpyxl==3.1.5 --with jsonschema==4.25.1 python contracts/v1/verify.py
```
