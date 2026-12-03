import json
from unittest.mock import patch

import pytest

from reporting_system_supervisor.telemetry import RunTrace


def test_export_contains_only_operational_fields(monkeypatch, capsys):
    monkeypatch.setenv("REPORTING_LANGSMITH_ENABLED", "true")
    monkeypatch.setenv("LANGSMITH_PROJECT", "test")
    trace = RunTrace("sensitive legacy run name")
    with patch("reporting_system_supervisor.telemetry.Client", autospec=True) as client:
        with pytest.raises(ValueError, match="sensitive workbook"):

            def fail(state):
                raise ValueError(state)

            trace.execute(lambda: trace.stage("finance", fail)("sensitive workbook"))
        export = client.return_value.create_run.call_args.kwargs
        assert export["inputs"] == {}
        assert export["outputs"]["status"] == "failed"
        assert export["outputs"]["stages"][0]["stage"] == "finance"
        assert export["extra"]["metadata"]["report_run_id"] == trace.run_id
        assert "sensitive" not in repr(export)
        assert "sensitive" not in capsys.readouterr().out


def test_export_outage_does_not_change_publication(monkeypatch, capsys):
    monkeypatch.setenv("REPORTING_LANGSMITH_ENABLED", "true")
    trace = RunTrace("legacy")
    with patch("reporting_system_supervisor.telemetry.Client", side_effect=OSError("sensitive")):
        assert trace.execute(lambda: "published") == "published"
    assert [json.loads(line)["status"] for line in capsys.readouterr().out.splitlines()] == [
        "started",
        "published",
        "trace_export_failed",
    ]
