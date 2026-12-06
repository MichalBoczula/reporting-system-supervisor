"""Run reservations, fenced checkpoints and the published edition catalog in classic MongoDB."""

import hashlib
import json
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Event, Thread
from uuid import uuid4

from langgraph.checkpoint.mongodb import MongoDBSaver
from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError, PyMongoError

from .handoffs import Handoffs
from .manifest import normalize, packages


class Conflict(ValueError):
    """The requested mutation does not match the stored run."""


class Busy(Conflict):
    """Another worker owns the run."""


def digest(value):
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(canonical.encode()).hexdigest()


class FencedCollection:
    """Commit a saver write and its worker-ownership check in the same MongoDB transaction."""

    def __init__(self, collection, runs, owner):
        self.collection, self.runs, self.owner = collection, runs, owner

    def __getattr__(self, name):
        return getattr(self.collection, name)

    def write(self, operation, *args, **kwargs):
        def commit(session):
            # A write on the lease document forces a conflict with any concurrent takeover.
            if not self.runs.update_one(self.owner, {"$inc": {"checkpoint_writes": 1}}, session=session).matched_count:
                raise Busy("Worker lease was replaced")
            return operation(*args, **kwargs, session=session)

        with self.runs.database.client.start_session() as session:
            return session.with_transaction(commit)

    def update_one(self, *args, **kwargs):
        return self.write(self.collection.update_one, *args, **kwargs)

    def bulk_write(self, *args, **kwargs):
        return self.write(self.collection.bulk_write, *args, **kwargs)


class Store:
    def __init__(self, db, lease_seconds=90):
        self.db = db
        self.handoffs = Handoffs(db)
        self.runs = db["report_runs"]
        self.runs.create_index([("edition", 1), ("reserved_revisions", 1)], unique=True)
        self.lease_seconds = lease_seconds

    def saver(self, owner):
        saver = MongoDBSaver(self.db.client, db_name=self.db.name)
        saver.checkpoint_collection = FencedCollection(saver.checkpoint_collection, self.runs, owner)
        saver.writes_collection = FencedCollection(saver.writes_collection, self.runs, owner)
        return saver

    def start(self, run_id, edition, revision, manifest):
        if not isinstance(run_id, str) or not run_id.strip() or not isinstance(edition, str) or not edition.strip():
            raise ValueError("A run ID and edition name are required")
        if type(revision) is not int or revision < 1:
            raise ValueError("Revision must be a positive integer")
        manifest = normalize(manifest)
        signature = digest([edition, revision, manifest])
        item = {
            "_id": run_id,
            "edition": edition,
            "revision": revision,
            "reserved_revisions": [revision],
            "packages": packages(include_hr="hr" in manifest),
            "request_hash": signature,
            "manifest": manifest,
            "manifest_hash": digest(manifest),
            "generation": 1,
            "thread": str(uuid4()),
            "history": [],
            "status": "queued",
            "reason": None,
        }
        try:
            self.runs.insert_one(item)
        except DuplicateKeyError as exc:
            current = self.runs.find_one({"_id": run_id})
            if current is None or current["request_hash"] != signature:
                raise Conflict("Run ID or edition revision already reserved for different input") from exc
            return current
        return item

    def replace(self, run_id, expected, manifest):
        current = self.runs.find_one({"_id": run_id})
        if not current:
            raise KeyError(run_id)
        manifest = normalize(manifest)
        new_hash = digest(manifest)
        if (
            current["manifest_hash"] == new_hash
            and current["history"]
            and current["history"][-1]["manifest_hash"] == expected
        ):
            return current
        if new_hash == expected:
            raise Conflict("Replacement must change the pinned manifest")
        if any(current["manifest"][key] != manifest[key] for key in ("kind", "period", "comparison")):
            raise Conflict("A different reporting period requires a new run")
        if current["manifest"].get("schema_version") != manifest.get("schema_version"):
            raise Conflict("Changing manifest version requires a new run")
        previous = {
            k: current[k] for k in ("generation", "thread", "revision", "manifest", "manifest_hash", "status", "reason")
        }
        query = {
            "_id": run_id,
            "manifest_hash": expected,
            "status": {"$in": ["blocked", "failed"]},
            "$or": [{"owner": {"$exists": False}}, {"expires": {"$lte": datetime.now(UTC)}}],
        }
        latest = self.runs.find_one({"edition": current["edition"]}, sort=[("revision", -1)])
        revision = latest["revision"] + 1
        try:
            result = self.runs.find_one_and_update(
                query,
                {
                    "$set": {
                        "thread": str(uuid4()),
                        "manifest": manifest,
                        "revision": revision,
                        "manifest_hash": new_hash,
                        "status": "queued",
                        "reason": None,
                    },
                    "$inc": {"generation": 1},
                    "$push": {"history": previous, "reserved_revisions": revision},
                    "$unset": {"owner": "", "expires": ""},
                },
                return_document=ReturnDocument.AFTER,
            )
        except DuplicateKeyError as exc:
            raise Conflict("Another run reserved the next revision; retry the replacement") from exc
        if not result:
            raise Conflict("Expected manifest, blocked or failed status, and a released worker lease are required")
        return result

    @contextmanager
    def claim(self, run_id):
        now = datetime.now(UTC)
        owner = {"_id": run_id, "owner": str(uuid4())}
        ttl = timedelta(seconds=self.lease_seconds)
        query = {"_id": run_id, "$or": [{"owner": {"$exists": False}}, {"expires": {"$lte": now}}]}
        doc = self.runs.find_one_and_update(
            query, {"$set": {"owner": owner["owner"], "expires": now + ttl}}, return_document=ReturnDocument.AFTER
        )
        if not doc:
            if not self.runs.find_one({"_id": run_id}, {"_id": 1}):
                raise KeyError(run_id)
            raise Busy("Run is active in another worker")
        stop = Event()

        def heartbeat():
            while not stop.wait(self.lease_seconds / 3):
                try:
                    if not self.runs.update_one(owner, {"$set": {"expires": datetime.now(UTC) + ttl}}).matched_count:
                        return
                except PyMongoError:
                    continue  # The next fenced write detects a takeover.

        thread = Thread(target=heartbeat, daemon=True)
        thread.start()
        try:
            yield doc, owner
        finally:
            stop.set()
            thread.join()
            self.runs.update_one(owner, {"$unset": {"owner": "", "expires": ""}})

    def update(self, owner, **values):
        if not self.runs.update_one(owner, {"$set": values}).matched_count:
            raise Busy("Worker lease was replaced")

    def publish(self, owner, edition):
        result = self.runs.update_one(
            {**owner, "published": {"$exists": False}},
            {
                "$set": {"status": "published", "reason": None, "published": edition},
                "$currentDate": {"published_at": True},
            },
        )
        if result.matched_count:
            return
        current = self.runs.find_one(owner, {"published": 1})
        if current is None:
            raise Busy("Worker lease was replaced")
        if current.get("published") != edition:
            raise Conflict("Publication retry disagrees with the committed edition")
