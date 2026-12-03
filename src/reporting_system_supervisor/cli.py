"""Single-execution worker for the Azure Container Apps Job."""

import argparse
import json
import os
from contextlib import ExitStack
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from azure.identity import ManagedIdentityCredential
from azure.storage.blob import ContainerClient
from pymongo import MongoClient

from .graph import Supervisor
from .store import Store
from .telemetry import RunTrace


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def inference_selector(endpoint, scope, credential, run_id=None):
    if urlsplit(endpoint).scheme != "https" or not urlsplit(endpoint).hostname:
        raise ValueError("INFERENCE_URL requires an HTTPS origin")
    url = endpoint.rstrip("/") + "/v1/findings/select"
    opener = build_opener(NoRedirect())

    def select(question, findings):
        token = credential.get_token(scope).token
        data = json.dumps({"question": question, "findings": findings}).encode()
        req = Request(url, data=data, headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"})
        if run_id is not None:
            req.add_header("X-Report-Run-Id", run_id)
        with opener.open(req, timeout=50) as response:
            return json.load(response)

    return select


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    for name in ("start", "resume", "replace"):
        sub = commands.add_parser(name)
        sub.add_argument("run_id")
        if name != "resume":
            sub.add_argument("manifest", type=Path)
        if name == "start":
            sub.add_argument("--edition", required=True)
            sub.add_argument("--revision", type=int, required=True)
        if name == "replace":
            sub.add_argument("--expected-manifest", required=True)
    args = parser.parse_args()
    trace = RunTrace(args.run_id)
    try:
        status = trace.execute(lambda: execute(args, trace))
    except Exception:
        # Details belong to the access-controlled run record. Do not print exception payloads.
        return 1
    return 0 if status == "published" else 2


def execute(args, trace):
    with ExitStack() as stack:
        mongo = stack.enter_context(MongoClient(os.environ["MONGODB_URI"], serverSelectionTimeoutMS=10000))
        store = Store(mongo[os.environ["MONGODB_DATABASE"]])
        if args.action == "start":
            store.start(args.run_id, args.edition, args.revision, json.loads(args.manifest.read_text()))
        if args.action == "replace":
            store.replace(args.run_id, args.expected_manifest, json.loads(args.manifest.read_text()))
        credential = stack.enter_context(ManagedIdentityCredential(client_id=os.environ.get("AZURE_CLIENT_ID")))

        def container(name):
            return stack.enter_context(ContainerClient.from_container_url(os.environ[name], credential=credential))

        inputs, outputs = container("INPUT_CONTAINER_URL"), container("OUTPUT_CONTAINER_URL")

        def read_blob(blob, version):
            return inputs.get_blob_client(blob, version_id=version).download_blob().readall()

        inference = inference_selector(
            os.environ["INFERENCE_URL"], os.environ["INFERENCE_SCOPE"], credential, trace.run_id
        )
        return Supervisor(store, read_blob, outputs, inference, observe=trace.stage).run(args.run_id)
