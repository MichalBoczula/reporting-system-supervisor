import json
from decimal import Decimal
from pathlib import Path

from jsonschema import Draft202012Validator
from openpyxl import load_workbook

CONTRACT = Path(__file__).resolve().parents[1] / "contracts/hr/v1"


def test_hr_contract_and_reference_workbooks():
    schema = json.loads((CONTRACT / "workbooks.schema.json").read_text())
    for name in ("workbooks", "handoffs"):
        Draft202012Validator.check_schema(json.loads((CONTRACT / f"{name}.schema.json").read_text()))
    for name in ("HR-monthly-template", "HR-2026-06-example"):
        book = load_workbook(CONTRACT / "fixtures" / f"{name}.xlsx", read_only=True)
        try:
            assert set(book.sheetnames) == set(schema["$defs"])
            for sheet, definition in schema["$defs"].items():
                assert list(next(book[sheet].values)) == list(definition["properties"])
            metadata = tuple(book["Submission"].values)[1]
            postings = [row for row in list(book["PersonnelCosts"].values)[1:] if any(row)]
            controls = tuple(book["ControlTotals"].values)[1]
            assert metadata[2] == "1.0"
            if name.endswith("template"):
                assert metadata[4] == "Draft" and not postings
                assert controls == (0, 0, 0, 0)
            else:
                assert metadata[1] == "2026-06" and metadata[4] == "Closed"
                included = sum(Decimal(str(row[5])) for row in postings if row[4] == "IncludedInProduction")
                additional = sum(Decimal(str(row[5])) for row in postings if row[4] == "Additional")
                assert controls == (len(postings), included + additional, included, additional)
                assert controls == (4, 4150.25, 2500, 1650.25)
        finally:
            book.close()
