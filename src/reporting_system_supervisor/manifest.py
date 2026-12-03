"""Canonicalize a reporting window and immutable blob references before reserving a run."""

import json
from datetime import date
from importlib.metadata import distribution


def packages():
    pins = {}
    for name in ("sales-analyst", "production-analyst", "financial-analyst", "documentalist"):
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
    if (
        not isinstance(value, dict)
        or set(value) != keys
        or value["kind"] not in ("quarter", "half_year", "annual", "multi_year")
    ):
        raise ValueError("Expected a report kind, both windows, Products and both department pin lists")
    result = {
        "kind": value["kind"],
        "period": window(value["period"]),
        "comparison": window(value["comparison"]),
        "products": ref(value["products"]),
    }
    for key in ("sales", "production"):
        if not isinstance(value[key], list):
            raise ValueError(f"{key} must be a list of blob versions")
        result[key] = sorted((ref(v) for v in value[key]), key=lambda v: (v["blob"], v["version_id"]))
    return result
