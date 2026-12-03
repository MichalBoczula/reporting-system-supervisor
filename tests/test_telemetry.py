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


def test_sdk_serializes_only_safe_run_metadata(monkeypatch):
    monkeypatch.setenv("LANGSMITH_API_KEY", "local-test-value")
    monkeypatch.setenv("LANGSMITH_PROJECT", "test")
    monkeypatch.setenv("REPORTING_LANGSMITH_ENABLED", "true")
    trace = RunTrace("00000000-0000-4000-8000-000000000001")
    with patch("langsmith.Client._create_run", autospec=True) as transport:
        assert trace.execute(lambda: "published") == "published"
    payload = transport.call_args.args[1]
    assert payload["extra"] == {"metadata": {"report_run_id": trace.run_id}}
    assert payload["inputs"] == {}
    assert payload["outputs"] == {"status": "published", "stages": []}


def test_inference_request_carries_worker_correlation():
    from reporting_system_supervisor.cli import inference_selector

    trace = RunTrace("00000000-0000-4000-8000-000000000001")
    with (
        patch("reporting_system_supervisor.cli.build_opener") as opener,
        patch("reporting_system_supervisor.cli.json.load"),
        patch("reporting_system_supervisor.cli.ManagedIdentityCredential") as credential,
    ):
        select = inference_selector("https://gateway.test", "api://test/.default", credential, trace.run_id)
        select("sensitive question", ["sensitive finding"])
        request = opener.return_value.open.call_args.args[0]
        assert dict((k.lower(), v) for k, v in request.header_items())["x-report-run-id"] == trace.run_id
