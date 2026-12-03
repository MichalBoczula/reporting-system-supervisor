"""Immutable JSON handoffs. LangGraph checkpoints carry a digest instead of a large BSON document."""

import hashlib
import json

from pymongo import UpdateOne

CHUNK_BYTES = 1024 * 1024


class Handoffs:
    def __init__(self, db):
        self.parts = db["handoff_parts"]
        self.parts.create_index([("sha256", 1), ("part", 1)], unique=True)

    def put(self, value):
        raw = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        digest = hashlib.sha256(raw).hexdigest()
        writes = []
        for number, offset in enumerate(range(0, len(raw), CHUNK_BYTES)):
            chunk = raw[offset : offset + CHUNK_BYTES]
            writes.append(UpdateOne({"sha256": digest, "part": number}, {"$setOnInsert": {"data": chunk}}, upsert=True))
        self.parts.bulk_write(writes, ordered=False)
        return digest

    def get(self, digest):
        parts = self.parts.find({"sha256": digest}, {"data": 1}).sort("part", 1)
        raw = b"".join(p["data"] for p in parts)
        if hashlib.sha256(raw).hexdigest() != digest:
            raise OSError("Stored handoff is missing or damaged; restore the checkpoint's referenced data")
        return json.loads(raw)
