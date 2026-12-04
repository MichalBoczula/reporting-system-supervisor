"""Integration with a replica set, real specialist packages, and an Azurite Blob container."""

import json
import multiprocessing
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4
from zipfile import ZipFile

import pytest
from azure.storage.blob import BlobServiceClient
from openpyxl import load_workbook
from pptx import Presentation
from pymongo import MongoClient

from reporting_system_supervisor import graph
from reporting_system_supervisor.graph import Supervisor
from reporting_system_supervisor.store import Busy, Conflict, Store, digest

ARCHIVE = Path(__file__).resolve().parents[1] / "contracts/v1/fixtures/h1-reference.zip"
HR_ARCHIVE = ARCHIVE.parents[2] / "hr/v1/fixtures/h1-hr-reference.zip"
RUN = "h1-reference"


def manifest(with_hr=False):
    with ZipFile(ARCHIVE) as z:
        catalog = json.loads(z.read("manifests/complete.json"))

    def pin(name):
        return {"blob": name, "version_id": "frozen-v1"}

    result = {
        "period": {"from_month": "2026-01", "through_month": "2026-06"},
        "comparison": {"from_month": "2025-01", "through_month": "2025-06"},
        "kind": "half_year",
        "products": pin(catalog["products"]),
        **{k: [pin(p) for p in catalog["workbooks"] if p.startswith(k.title() + "/")] for k in ("sales", "production")},
    }
    if with_hr:
        with ZipFile(HR_ARCHIVE) as archive:
            result.update(schema_version=2, hr=[pin(name) for name in archive.namelist()])
    return result


def read_blob(name, version):
    assert version == "frozen-v1"
    with ZipFile(HR_ARCHIVE if name.startswith("HR/") else ARCHIVE) as z:
        return z.read(name)


def selection(question, findings):
    assert question and findings
    return {"index": 1, "finding": findings[0]}


@contextmanager
def services(name):
    with (
        MongoClient(os.environ["RS_MONGO"], serverSelectionTimeoutMS=5000) as mongo,
        BlobServiceClient.from_connection_string(os.environ["RS_BLOB"], api_version="2023-11-03") as service,
    ):
        store = Store(mongo[name], lease_seconds=3)
        container = service.get_container_client(name)
        yield store, container


@pytest.fixture
def resources():
    if not os.getenv("RS_MONGO") or not os.getenv("RS_BLOB"):
        pytest.skip("Set RS_MONGO and RS_BLOB to run the MongoDB/Azurite integration suite")
    name = "rs" + uuid4().hex
    with services(name) as (store, container):
        container.create_container()
        try:
            yield name, store, container
        finally:
            container.delete_container()
            store.db.client.drop_database(name)


def crash_at_finance(name, with_hr):
    with services(name) as (store, container):
        barrier = Barrier(3 if with_hr else 2, timeout=12)

        def counted(k, func):
            def run(req, reader):
                barrier.wait()
                result = func(req, reader)
                store.db.calls.insert_one({"stage": k})
                return result

            return run

        def crash(_):
            os._exit(73)

        with (
            patch.dict(graph.DEPARTMENTS, {k: counted(k, f) for k, f in graph.DEPARTMENTS.items()}),
            patch.object(graph, "financial", crash),
        ):
            Supervisor(store, read_blob, container, selection).run(RUN)


@pytest.mark.parametrize("with_hr", [False, True])
def test_hard_restart_recovers_same_thread_and_publishes_once(resources, with_hr):
    name, store, container = resources
    spec = manifest(with_hr)
    with ThreadPoolExecutor(4) as pool:
        starts = list(pool.map(lambda _: store.start(RUN, "H1-2026", 1, spec), range(4)))
    assert len({d["thread"] for d in starts}) == 1
    with pytest.raises(Conflict):
        store.start("other", "H1-2026", 1, spec)
    with pytest.raises(Conflict):
        store.start(RUN, "H1-2026", 2, spec)
    child = multiprocessing.get_context("spawn").Process(target=crash_at_finance, args=(name, with_hr))
    child.start()
    child.join(45)
    if child.is_alive():
        child.kill()
        child.join()
    assert child.exitcode == 73
    expected = {"sales", "production", "hr"} if with_hr else {"sales", "production"}
    assert {d["stage"] for d in store.db.calls.find()} == expected
    assert store.runs.count_documents({"published": {"$exists": True}}) == 0
    sup = Supervisor(store, read_blob, container, selection)
    with pytest.raises(Busy):
        sup.run(RUN)
    time.sleep(3.2)
    with patch.dict(
        graph.DEPARTMENTS, {k: lambda *_: pytest.fail("Repeated a completed department") for k in graph.DEPARTMENTS}
    ):
        assert sup.run(RUN) == "published"
        assert sup.run(RUN) == "published"
    doc = store.runs.find_one({"_id": RUN})
    assert doc["thread"] == starts[0]["thread"]
    assert store.runs.count_documents({"status": "published"}) == 1
    assert len(list(container.list_blobs())) == 2
    for ext in ("xlsx", "pptx"):
        ref = doc["published"][ext]
        assert sha256(container.download_blob(ref["blob"]).readall()).hexdigest() == ref["sha256"]
    assert ("hr-analyst" in doc["packages"]) == with_hr
    if with_hr:
        workbook = load_workbook(BytesIO(container.download_blob(doc["published"]["xlsx"]["blob"]).readall()))
        assert workbook["Personnel costs"]["C6"].value == 20270.25
        workbook.close()
        deck = Presentation(BytesIO(container.download_blob(doc["published"]["pptx"]["blob"]).readall()))
        assert any(
            shape.name == "title" and shape.text == "Personnel costs" for page in deck.slides for shape in page.shapes
        )
    if with_hr and (destination := os.getenv("RS_EVIDENCE")):
        Path(destination).write_text(
            json.dumps(
                {
                    "thread": doc["thread"],
                    "exit_before_finance": child.exitcode,
                    "department_calls": store.db.calls.count_documents({}),
                    "published_editions": 1,
                    "edition": doc["published"],
                    "packages": doc["packages"],
                },
                indent=2,
            )
        )


def test_replacement_retains_lineage_and_reuses_unaffected_branch(resources):
    _, store, container = resources
    spec = manifest()
    incomplete = {**spec, "sales": [p for p in spec["sales"] if "2026-06" not in p["blob"]]}
    original = store.start(RUN, "H1-2026", 1, incomplete)
    sup = Supervisor(store, read_blob, container, selection)
    assert sup.run(RUN) == "blocked"
    assert "2026-06" in store.runs.find_one({"_id": RUN})["reason"]
    with pytest.raises(Conflict):
        store.replace(RUN, "stale", spec)
    new = store.replace(RUN, original["manifest_hash"], spec)
    assert new["revision"] == 2 and new["history"][0]["thread"] == original["thread"]
    assert store.replace(RUN, original["manifest_hash"], spec)["thread"] == new["thread"]
    with patch.dict(graph.DEPARTMENTS, {"production": lambda *_: pytest.fail("Unchanged production reran")}):
        assert sup.run(RUN) == "published"
    assert all("/r2/" in b.name for b in container.list_blobs())


def test_retry_limit_and_replay(resources):
    _, store, container = resources
    store.start(RUN, "H1-2026", 1, manifest())
    attempts = []

    def offline(*_):
        attempts.append(1)
        raise TimeoutError("Inference unavailable")

    with pytest.raises(TimeoutError):
        Supervisor(store, read_blob, container, offline).run(RUN)
    assert len(attempts) == 3
    assert store.runs.count_documents({"status": "failed", "published": {"$exists": False}}) == 1
    assert Supervisor(store, read_blob, container, selection).run(RUN) == "published"


def test_recheck_both_artifacts_before_catalog_commit(resources):
    _, store, container = resources
    store.start(RUN, "H1-2026", 1, manifest())
    sup = Supervisor(store, read_blob, container, selection)
    assert sup.run(RUN, stop_before="publish") == "running"
    container.upload_blob("editions/H1-2026/r1/report.pptx", b"damaged", overwrite=True)
    assert sup.run(RUN) == "blocked"
    assert store.runs.count_documents({"published": {"$exists": True}}) == 0
    assert "checksum" in store.runs.find_one({"_id": RUN})["reason"]


def test_stale_worker_cannot_write_a_checkpoint_or_publish(resources):
    _, store, _ = resources
    store.start(RUN, "H1-2026", 1, manifest())
    with store.claim(RUN) as (_, owner):
        saver = store.saver(owner)
        store.runs.update_one(owner, {"$set": {"owner": "successor"}})
        with pytest.raises(Busy):
            saver.checkpoint_collection.update_one({"_id": "stale"}, {"$set": {"value": True}}, upsert=True)
        with pytest.raises(Busy):
            store.publish(owner, {"edition": "stale"})
        assert saver.checkpoint_collection.count_documents({"_id": "stale"}) == 0


def test_manifest_is_order_independent_and_requires_blob_versions():
    from reporting_system_supervisor.manifest import normalize

    spec = manifest()
    assert digest(normalize(spec)) == digest(normalize({**spec, "sales": list(reversed(spec["sales"]))}))
    with pytest.raises(ValueError, match="version_id"):
        normalize({**spec, "products": {"blob": "Products.xlsx"}})


def test_lost_publication_ack_leaves_one_catalog_commit(resources):
    _, store, container = resources
    store.start(RUN, "H1-2026", 1, manifest())
    publish = store.publish
    committed = []

    def lose_first_ack(owner, edition):
        publish(owner, edition)
        committed.append(store.runs.find_one(owner)["published_at"])
        if len(committed) == 1:
            raise TimeoutError("Lost acknowledgment after MongoDB committed")

    with patch.object(store, "publish", lose_first_ack):
        assert Supervisor(store, read_blob, container, selection).run(RUN) == "published"
    assert len(committed) == 2 and committed[0] == committed[1]
    assert store.runs.count_documents({"published": {"$exists": True}}) == 1


def test_large_handoff_is_replayable_without_an_oversized_checkpoint(resources):
    _, store, _ = resources
    value = {"evidence": "abcdef0123456789" * (1024 * 1024 + 1)}
    ref = store.handoffs.put(value)
    assert store.handoffs.put(value) == ref
    assert store.handoffs.parts.count_documents({"sha256": ref}) == 17
    assert store.handoffs.get(ref) == value
    store.handoffs.parts.delete_one({"sha256": ref, "part": 1})
    with pytest.raises(OSError, match="damaged"):
        store.handoffs.get(ref)


def test_correct_hr_version_reuses_sales_and_production(resources):
    _, store, container = resources
    fixed = manifest(with_hr=True)
    bad = {**fixed, "hr": [{**r, "version_id": "draft"} if "2026-06" in r["blob"] else r for r in fixed["hr"]]}
    original = store.start(RUN, "H1-2026", 1, bad)

    def read(name, version):
        if version == "draft":
            return (HR_ARCHIVE.parent / "HR-monthly-template.xlsx").read_bytes()
        return read_blob(name, version)

    sup = Supervisor(store, read, container, selection)
    with patch.object(graph, "financial", side_effect=AssertionError("Finance ran before HR reconciled")):
        assert sup.run(RUN) == "blocked"
    assert not list(container.list_blobs())
    with pytest.raises(Conflict, match="version"):
        store.replace(RUN, original["manifest_hash"], manifest())
    new = store.replace(RUN, original["manifest_hash"], fixed)
    assert new["history"][-1]["manifest"] == original["manifest"]
    assert new["packages"] == original["packages"]
    with patch.dict(
        graph.DEPARTMENTS,
        {key: lambda *_: pytest.fail("Unchanged department reran") for key in ("sales", "production")},
    ):
        assert sup.run(RUN) == "published"


def test_v2_requires_hr_and_preserves_legacy_hashes():
    from reporting_system_supervisor.manifest import normalize

    spec = manifest(with_hr=True)
    assert digest(normalize(spec)) == digest(normalize({**spec, "hr": list(reversed(spec["hr"]))}))
    for invalid in (
        {**spec, "schema_version": 1},
        {**spec, "hr": []},
        {**spec, "schema_version": 2.0},
        {k: v for k, v in spec.items() if k != "hr"},
        {k: v for k, v in spec.items() if k != "schema_version"},
    ):
        with pytest.raises(ValueError):
            normalize(invalid)
    legacy = manifest()
    assert normalize(legacy) == {
        **legacy,
        "sales": sorted(legacy["sales"], key=lambda r: r["blob"]),
        "production": sorted(legacy["production"], key=lambda r: r["blob"]),
    }
