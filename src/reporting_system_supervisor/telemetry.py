"""Payload-free reporting telemetry. One trace per execution attempt."""

import json
import os
from contextlib import closing
from datetime import UTC, datetime
from time import monotonic
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from langsmith import Client, tracing_context


def correlation_id(value):
    try:
        return str(UUID(value))
    except ValueError:
        # Legacy CLI runs can use a human-supplied name. Keep it out of telemetry.
        return str(uuid5(NAMESPACE_URL, "reporting-system/" + value))


class RunTrace:
    def __init__(self, run_id):
        self.run_id = correlation_id(run_id)
        self.attempt = uuid4()
        self.stages = []

    def stage(self, name, action):
        def measured(state):
            start = monotonic()
            try:
                return action(state)
            finally:
                self.stages.append({"stage": name, "duration_ms": round((monotonic() - start) * 1000)})

        return measured

    def event(self, status):
        print(
            json.dumps(
                {
                    "component": "worker",
                    "event": "execution",
                    "run_id": self.run_id,
                    "trace_id": str(self.attempt),
                    "status": status,
                }
            ),
            flush=True,
        )

    def execute(self, action):
        started = datetime.now(UTC)
        self.event("started")
        status = "failed"
        try:
            # LangGraph state can contain workbook errors and financial findings.
            with tracing_context(enabled=False):
                result = action()
            if result in {"running", "published", "blocked", "failed"}:
                status = result
            return result
        finally:
            self.event(status)
            if os.getenv("REPORTING_LANGSMITH_ENABLED") == "true":
                try:
                    with closing(
                        Client(auto_batch_tracing=False, timeout_ms=3000, omit_traced_runtime_info=True)
                    ) as client:
                        client.create_run(
                            name="board-report",
                            run_type="chain",
                            id=self.attempt,
                            project_name=os.environ["LANGSMITH_PROJECT"],
                            start_time=started,
                            end_time=datetime.now(UTC),
                            inputs={},
                            outputs={"status": status, "stages": self.stages},
                            extra={"metadata": {"report_run_id": self.run_id}},
                        )
                except Exception:
                    self.event("trace_export_failed")
