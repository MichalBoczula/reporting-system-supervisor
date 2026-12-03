"""Verify the frozen v1 workbooks, handoffs and financial oracle."""

import json
from collections import Counter
from datetime import date
from io import BytesIO
from pathlib import Path
from zipfile import ZipFile

from jsonschema import Draft202012Validator, FormatChecker
from openpyxl import load_workbook

ROOT = Path(__file__).parent


def read(name):
    return json.loads((ROOT / name).read_text())


def validator(document, name):
    return Draft202012Validator({**document, "$ref": f"#/$defs/{name}"}, format_checker=FormatChecker())


def check_book(sheet_contracts, book, department):
    result = {}
    for sheet in book:
        rows = iter(sheet.values)
        keys = next(rows)
        kind = department + "ControlTotals" if sheet.title == "ControlTotals" else sheet.title
        assert list(keys) == list(sheet_contracts["$defs"][kind]["properties"])
        check = validator(sheet_contracts, kind)
        result[sheet.title] = []
        for cells in rows:
            row = dict(zip(keys, cells, strict=True))
            row = {k: v.strftime("%Y-%m-%d") if isinstance(v, date) else v for k, v in row.items()}
            check.validate(row)
            result[sheet.title].append(row)
    return result


def reconcile(data, department):
    if department == "Sales":
        rows = data["SalesLines"]
        for row in rows:
            assert row["quantity"] * row["unit_price_pln"] - row["discount_pln"] == row["net_revenue_pln"]
        return {
            "net_units": sum(r["quantity"] for r in rows),
            "net_revenue_pln": sum(r["net_revenue_pln"] for r in rows),
        }
    rows = data["ProductionBatches"]
    return {
        "good_units": sum(r["good_units"] for r in rows),
        "production_cost_pln": sum(r["materials_pln"] + r["labor_pln"] + r["overhead_pln"] for r in rows),
        "investment_pln": sum(r["amount_pln"] for r in data["Investments"]),
    }


def main():
    sheets = read("workbooks.schema.json")
    handoffs = read("handoffs.schema.json")
    for doc in (sheets, handoffs):
        Draft202012Validator.check_schema(doc)
    for name, payload in read("examples/handoffs.json").items():
        validator(handoffs, name).validate(payload)
    totals = {key: Counter() for key in read("fixtures/expected.json")}
    with ZipFile(ROOT / "fixtures/h1-reference.zip") as archive:
        manifest = json.loads(archive.read("manifests/complete.json"))
        missing = json.loads(archive.read("manifests/missing-june-sales.json"))
        expected = {
            f"{dep}/{dep}_{year}-{month:02}.xlsx"
            for dep in ("Sales", "Production")
            for year in (2025, 2026)
            for month in range(1, 7)
        }
        assert len(manifest["workbooks"]) == 24 and set(manifest["workbooks"]) == expected
        assert set(missing["workbooks"]) == expected - {"Sales/Sales_2026-06.xlsx"}
        product_book = load_workbook(BytesIO(archive.read(manifest["products"])), read_only=True)
        products = {row["product_id"] for row in check_book(sheets, product_book, "")["Products"]}
        for path in manifest["workbooks"]:
            department = path.split("/")[0]
            book = load_workbook(BytesIO(archive.read(path)), read_only=True)
            data = check_book(sheets, book, department)
            (submission,) = data["Submission"]
            month = submission["period_month"]
            assert submission["status"] == "Closed" and submission["department"] == department
            assert path == f"{department}/{department}_{month}.xlsx"
            for rows in data.values():
                for row in rows:
                    assert not row.get("product_id") or row["product_id"] in products
            (control,) = data["ControlTotals"]
            assert control == reconcile(data, department)
            totals[month[:4] + "-H1"].update(control)
            if month in totals:
                totals[month].update(control)
    assert {key: dict(value) for key, value in totals.items()} == read("fixtures/expected.json")


if __name__ == "__main__":
    main()
