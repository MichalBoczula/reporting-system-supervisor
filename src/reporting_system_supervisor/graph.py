"""Build the reporting supersteps and validate all side effects before publication."""

from hashlib import sha256
from http.client import RemoteDisconnected
from typing import TypedDict
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from zipfile import BadZipFile

from azure.core.exceptions import HttpResponseError, ResourceNotFoundError, ServiceRequestError, ServiceResponseError
from jsonschema.exceptions import ValidationError
from langgraph.graph import END, START, StateGraph
from langgraph.types import RetryPolicy
from pymongo.errors import AutoReconnect
from reporting_system_documentalist import stage
from reporting_system_financial_analyst import analyze as financial
from reporting_system_hr_analyst import WorkbookError as HRError
from reporting_system_hr_analyst import analyze as hr
from reporting_system_production_analyst import WorkbookError as ProductionError
from reporting_system_production_analyst import analyze as production
from reporting_system_sales_analyst import WorkbookError as SalesError
from reporting_system_sales_analyst import analyze as sales

from .manifest import departments, packages
from .store import Busy

DEPARTMENTS = {"sales": sales, "production": production, "hr": hr}


class State(TypedDict, total=False):
    sales: dict
    production: dict
    hr: dict
    report: str
    pair: dict
    blocked: str


def transient(exc):
    if isinstance(exc, (HTTPError, HttpResponseError)):
        return getattr(exc, "code", None) in (408, 429, 500, 502, 503, 504) or getattr(exc, "status_code", None) in (
            408,
            429,
            500,
            502,
            503,
            504,
        )
    return isinstance(
        exc,
        (
            AutoReconnect,
            ServiceRequestError,
            ServiceResponseError,
            TimeoutError,
            ConnectionError,
            RemoteDisconnected,
            URLError,
        ),
    )


def make_graph(store, doc, owner, read_blob, container, inference, observe=None):
    manifest = doc["manifest"]
    active = departments(manifest)
    retry = RetryPolicy(max_attempts=3, initial_interval=0.2, max_interval=1, jitter=False, retry_on=transient)
    graph = StateGraph(State)

    def department(name):
        def analyze(state):
            if name in state and "handoff" in state[name]:
                return {}  # This branch was already validated against these exact pins.
            req = {k: manifest[k] for k in ("period", "comparison")}
            if name != "hr":
                req["products"] = manifest["products"]
            req.update(run_id=doc["_id"], department="HR" if name == "hr" else name.title(), workbooks=manifest[name])
            try:
                result = DEPARTMENTS[name](req, read_blob)
                return {name: {"handoff": store.handoffs.put(result.handoff)}}
            except (SalesError, ProductionError, HRError, BadZipFile, ResourceNotFoundError, FileNotFoundError) as exc:
                return {name: {"error": f"{name}: {exc}"}}

        return analyze

    def check(state):
        return {"blocked": " | ".join(state[k]["error"] for k in active if "error" in state[k])}

    def finance(state):
        payload = {
            "period": manifest["period"],
            "comparison": manifest["comparison"],
            **{k: store.handoffs.get(state[k]["handoff"]) for k in active},
        }
        return {"report": store.handoffs.put(financial(payload))}

    def prioritize(state):
        report = store.handoffs.get(state["report"])
        findings = report["findings"]
        if not findings:
            return {}
        options = [f["text"][:220] for f in findings[:8]]
        reply = inference("Which finding best summarizes the change in net revenue?", options)
        index = reply.get("index")
        if (
            type(index) is not int
            or not 0 <= index <= len(options)
            or reply.get("finding") != (options[index - 1] if index else None)
        ):
            raise ValueError("Inference returned an unapproved finding")
        if index <= 1:
            return {}
        return {
            "report": store.handoffs.put(
                {**report, "findings": [findings[index - 1], *findings[: index - 1], *findings[index:]]}
            )
        }

    def documents(state):
        return {"pair": stage(store.handoffs.get(state["report"]), doc["edition"], doc["revision"], container)}

    def publish(state):
        pair = state["pair"]
        if pair["run_id"] != doc["_id"]:
            raise ValueError("Artifact handoff belongs to another run")
        for ext in ("xlsx", "pptx"):
            ref = pair[ext]
            path = f"editions/{quote(doc['edition'], safe='')}/r{doc['revision']}/report.{ext}"
            if ref["blob"] != path:
                raise ValueError(f"Unexpected {ext} edition path")
            digestor = sha256()
            for chunk in container.get_blob_client(path).download_blob().chunks():
                digestor.update(chunk)
            if digestor.hexdigest() != ref["sha256"]:
                raise ValueError(f"Stored {ext} checksum differs")
        edition = {
            "run_id": doc["_id"],
            "name": doc["edition"],
            "revision": doc["revision"],
            "period_type": manifest["kind"],
            "period": manifest["period"],
            "manifest_hash": doc["manifest_hash"],
            "xlsx": pair["xlsx"],
            "pptx": pair["pptx"],
        }
        store.publish(owner, edition)
        return {}

    def add_stage(name, action, **kwargs):
        graph.add_node(name, observe(name, action) if observe else action, **kwargs)

    for name in active:
        add_stage("analyze_" + name, department(name), retry_policy=retry)
        graph.add_edge(START, "analyze_" + name)
    add_stage("check", check)
    graph.add_edge(["analyze_" + k for k in active], "check")
    graph.add_conditional_edges("check", lambda s: END if s["blocked"] else "finance", [END, "finance"])
    for name, action in (
        ("finance", finance),
        ("prioritize", prioritize),
        ("documents", documents),
        ("publish", publish),
    ):
        add_stage(name, action, retry_policy=retry)
    for left, right in (
        ("finance", "prioritize"),
        ("prioritize", "documents"),
        ("documents", "publish"),
        ("publish", END),
    ):
        graph.add_edge(left, right)
    return graph.compile(checkpointer=store.saver(owner))


class Supervisor:
    def __init__(self, store, read_blob, container, inference, *, observe=None):
        self.observe = observe
        self.store, self.read_blob, self.container, self.inference = store, read_blob, container, inference

    def run(self, run_id, *, stop_before=None):
        with self.store.claim(run_id) as (doc, owner):
            if doc["status"] in ("published", "blocked"):
                return doc["status"]
            if doc["packages"] != packages(include_hr="hr" in doc["manifest"]):
                raise ValueError("Resume with the specialist packages pinned at run creation")
            graph = make_graph(self.store, doc, owner, self.read_blob, self.container, self.inference, self.observe)
            config = {"configurable": {"thread_id": doc["thread"]}}
            self.store.update(owner, status="running", reason=None)
            try:
                snapshot = graph.get_state(config)
                initial = None if snapshot.created_at else {"blocked": ""}
                if initial is not None and doc["history"]:
                    old = doc["history"][-1]
                    previous = graph.get_state({"configurable": {"thread_id": old["thread"]}}).values
                    for k in departments(doc["manifest"]):
                        keys = ("period", "comparison", k) if k == "hr" else ("products", "period", "comparison", k)
                        same = all(old["manifest"][field] == doc["manifest"][field] for field in keys)
                        if same and "handoff" in previous.get(k, {}):
                            initial[k] = previous[k]
                graph.invoke(
                    initial, config, durability="sync", interrupt_before=[stop_before] if stop_before else None
                )
                snapshot = graph.get_state(config)
                if snapshot.next:
                    return "running"
                if reason := snapshot.values.get("blocked"):
                    self.store.update(owner, status="blocked", reason=reason)
                    return "blocked"
                return self.store.runs.find_one({"_id": run_id}, {"status": 1})["status"]
            except Busy:
                raise
            except Exception as exc:
                # The catalog commit can survive a failure in the following checkpoint write.
                current = self.store.runs.find_one(owner, {"status": 1})
                if current and current["status"] == "published":
                    return "published"
                status = "blocked" if isinstance(exc, (ValueError, ValidationError, BadZipFile)) else "failed"
                self.store.update(owner, status=status, reason=str(exc)[:1500])
                if status == "failed":
                    raise
                return status
