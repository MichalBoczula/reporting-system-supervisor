# Reporting System Supervisor

One ACA Job runs the LangGraph supervisor and four locked specialist packages. Sales and Production validate closed, version-pinned workbooks in parallel. Finance reconciles their handoffs. The inference gateway can move one approved finding to the front of the report. Documentalist stages the Excel and PowerPoint files. The supervisor reads both back, checks their paths and SHA-256 values, then publishes them together in one MongoDB update.

## Run a job

Use Python 3.14 and `uv sync --locked`. The built image exposes the same `report-supervisor` commands as the local package. Supply a JSON manifest with a report kind, the two inclusive month windows, the Products blob version and a list of blob versions for each department. Include one closed workbook per department per month across both windows. The following illustrates the shape for one workbook in each list. Extend both lists to cover the selected windows.

```json
{
  "kind": "quarter",
  "period": {"from_month": "2026-01", "through_month": "2026-03"},
  "comparison": {"from_month": "2025-01", "through_month": "2025-03"},
  "products": {"blob": "Products.xlsx", "version_id": "<blob version>"},
  "sales": [{"blob": "Sales/Sales_2026-01.xlsx", "version_id": "<blob version>"}],
  "production": [{"blob": "Production/Production_2026-01.xlsx", "version_id": "<blob version>"}]
}
```

```sh
report-supervisor start run-001 manifest.json --edition 2026-Q1 --revision 1
report-supervisor resume run-001
report-supervisor replace run-001 corrected.json --expected-manifest <previous-manifest-hash>
```

Configure MONGODB_URI for a classic MongoDB replica set and MONGODB_DATABASE for this application. The worker uses transactions to fence checkpoint writes against a concurrent lease takeover. Set INPUT_CONTAINER_URL and OUTPUT_CONTAINER_URL to private Blob container URLs, INFERENCE_URL to the private HTTPS gateway origin and INFERENCE_SCOPE to the API's application ID URI with /.default. The Job uses its managed identity. AZURE_CLIENT_ID selects a user-assigned identity. Give it versioned input read access, output Blob write/read access and the Inference.Invoke role. The gateway certificate chain must be trusted by the worker.

## Recovery and publication

The run ID identifies an idempotent start. The worker reserves an edition name and revision. Replaying a start with different pins or racing another run for the same edition revision raises a conflict. An expiring worker lease is renewed during active processing. After a crash the next execution resumes the same MongoDB-backed LangGraph thread. A stopped worker that later wakes up cannot commit checkpoints or publish over its replacement. Nodes retry transient network/service errors at most three times per execution.

Graph checkpoints reference intermediate handoffs by SHA-256. The private handoff_parts collection stores them in 1 MiB chunks so row-level evidence can exceed MongoDB's single-document limit. A replay reuses matching chunks. Each read verifies the full content before passing it to the next agent.

An invalid submission blocks the run with a reason. A corrected manifest creates a new generation and reserves a new storage revision. Prior manifests, checkpoint thread IDs and reasons remain available in run history. The new graph reuses a validated department handoff only if its Products, workbook and period pins are unchanged. Finance, inference, rendering and publication are recomputed. Published runs are immutable. Subsequent corrections to an already published edition use a new run and revision.

The board catalog reads report_runs documents with status published. Each published field contains the two verified version-specific paths and checksums, reporting window, edition name, revision and source manifest hash. A staged blob alone is invisible to the catalog. A newer blocked run does not affect an earlier publication.

## Integration tests

Start a classic MongoDB replica set and an Azurite Blob service. Set RS_MONGO to the replica-set URI and RS_BLOB to the emulator connection string. Run `uv run --locked pytest`. CI starts both dependencies. The integration test kills a separate worker process on entry to Finance, resumes the same thread, and checks the published files. Other tests cover competing reservations, input replacement, bounded inference retries, corrupt staged output and fenced writes. The local run uses the real department, finance and document packages with an inference test double and the frozen H1 workbooks. A successful CI run uploads recovery-evidence.json.

## Three-department runs

A new input manifest has the integer field `schema_version` set to 2. Include `products`, `sales`, `production` and `hr` alongside the existing kind and windows. Each HR entry is a blob name and immutable version_id. Supply one closed HR workbook for each month in the union of both windows, including zero-activity months. The H1 CI fixture uses the closed June HR example and eleven closed zero-activity workbooks.

The three branches execute in parallel. Finance starts after each branch returns a validated handoff. Correct a blocked HR input by replacing its pinned version using the expected manifest hash. The new revision reuses valid Sales and Production checkpoints when their inputs match. Changing reporting manifest versions requires a fresh run.

Unversioned manifests retain the two-department graph and canonical hash. A run retains its original specialist pins across retries and corrections. Resume a historical run with the worker release matching its recorded pins.
