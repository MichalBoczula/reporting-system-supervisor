"""Canonicalize a reporting window and immutable blob references before reserving a run."""

import json
from datetime import date
from importlib.metadata import distribution


def departments(manifest):
    return ("sales", "production", "hr") if manifest.get("schema_version") == 2 else ("sales", "production")


def packages(*, include_hr=True):
    pins = {}
    names = ["sales-analyst", "production-analyst", "financial-analyst", "documentalist"]
    if include_hr:
        names.append("hr-analyst")
    for name in names:
        dist = distribution("reporting-system-" + name)
        source = json.loads(dist.read_text("direct_url.json") or "{}")
        pins[name] = {"version": dist.version, "url": source.get("url")}
    return pins


def ref(value):
    if (
        not isinstance(value, dict)
        or set(value) != {"blob", "version_id"}
        or not all(isinstance(v, str) and v.strip() for v in value.values())
    ):
        raise ValueError("Each blob requires a nonempty name and immutable version_id")
    return dict(value)


def window(value):
    if not isinstance(value, dict) or set(value) != {"from_month", "through_month"}:
        raise ValueError("Window requires from_month and through_month")
    for month in value.values():
        if not isinstance(month, str) or len(month) != 7 or date.fromisoformat(month + "-01").isoformat()[:7] != month:
            raise ValueError("Expected a calendar month YYYY-MM")
    if value["from_month"] > value["through_month"]:
        raise ValueError("Reversed reporting window")
    return dict(value)


def normalize(value):
    keys = {"kind", "period", "comparison", "products", "sales", "production"}
    if not isinstance(value, dict):
        raise ValueError("Expected a reporting manifest object")
    if "schema_version" in value:
        if type(value["schema_version"]) is not int or value["schema_version"] != 2:
            raise ValueError("Unsupported reporting manifest version")
        keys.update(("schema_version", "hr"))
    if set(value) != keys or value["kind"] not in ("quarter", "half_year", "annual", "multi_year"):
        raise ValueError(
            "Expected report kind, windows, Products and the department pin lists for this manifest version"
        )
    result = {
        "kind": value["kind"],
        "period": window(value["period"]),
        "comparison": window(value["comparison"]),
        "products": ref(value["products"]),
    }
    if "schema_version" in value:
        result["schema_version"] = value["schema_version"]
    for key in departments(value):
        if not isinstance(value[key], list):
            raise ValueError(f"{key} must be a list of blob versions")
        if key == "hr" and not value[key]:
            raise ValueError("HR requires pinned monthly submissions, including zero-activity months")
        result[key] = sorted((ref(v) for v in value[key]), key=lambda v: (v["blob"], v["version_id"]))
    return result
