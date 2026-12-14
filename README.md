# Azure Functions Document Processing

An event-driven document-processing workflow built around Azure Functions
(Python v2 programming model): documents arrive over HTTP or as blobs, are
queued, then run through a processing pipeline — extract, classify,
summarize, pull entities (dates, amounts, emails), and build an index
record shaped for Azure AI Search.

The infrastructure is defined in Bicep with a managed-identity-first
security model (Entra ID + Azure RBAC, Key Vault references, no keys in
app settings), and CI/CD is provided both ways: GitHub Actions and
Azure DevOps. A production support runbook lives in
[`docs/runbook.md`](docs/runbook.md).

## Architecture

```
                ┌────────────────── Azure (deployment-ready pattern) ──────────────────┐
                │                                                                        │
  POST /api/    │  HTTP trigger ──► Storage Queue ──► Queue trigger ──► result record    │
  documents ────┼─► (function_app)   process-        (pipeline)         (processed       │
                │                     document                          container /      │
  Blob upload ──┼─► Blob trigger ─────────────────► (pipeline)          AI Search index) │
  incoming/     │     incoming/{name}                                                    │
                │                                                                        │
                │  Function App (Linux, Python, system-assigned managed identity)        │
                │    ├─ RBAC: Storage Blob Data Contributor                              │
                │    ├─ RBAC: Storage Queue Data Contributor                             │
                │    └─ RBAC: Key Vault Secrets User ──► Key Vault (references + SDK)    │
                │  Application Insights + Log Analytics (structured events, KQL)         │
                └────────────────────────────────────────────────────────────────────────┘

  Locally: local_harness.py (FastAPI) drives the exact same handlers —
  submit → queue → process → result — with no Azure resources involved.
```

Pipeline stages (`pipeline/stages.py`, each a pure, unit-tested function):

1. **Extract** — Unicode/whitespace normalization (format extractors such
   as PDF/OCR slot in here in production).
2. **Classify** — keyword/rule-based category (invoice, contract, policy,
   support, other) with a confidence score. This is the seam where an
   Azure OpenAI / AI Foundry model call would go behind the same
   interface.
3. **Summarize** — extractive summary (top-scoring sentences).
4. **Extract entities** — dates, monetary amounts, emails via regex.
5. **Index record** — flat document with `@search.action`, shaped for the
   Azure AI Search indexing API.

## Quickstart (local, no Azure needed)

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m pytest tests/ -q          # 23 tests
uvicorn local_harness:app --reload --port 8000
```

```bash
curl localhost:8000/health

curl -X POST localhost:8000/documents -H 'Content-Type: application/json' -d '{
  "title": "Vendor invoice — December",
  "text": "Invoice INV-1042. Bill to Accounts Payable. Amount due $4,250.00 by 2026-12-31. Payment terms Net 30. Questions: billing@example.com."
}'
# → 201 with category "invoice", summary, entities, and the AI Search
#   index record. Then: GET /documents/{id}
```

Interactive docs at `http://localhost:8000/docs`.

## Deploying to Azure (pattern, not done by this repo)

```bash
az group create --name rg-docproc --location eastus
az deployment group create --resource-group rg-docproc \
  --template-file infra/main.bicep --parameters infra/parameters.json
# then deploy the code via either pipeline below
```

CI/CD, both ways (the role allows Azure DevOps **or** GitHub Actions):

- **GitHub Actions** — [`.github/workflows/ci-cd.yml`](.github/workflows/ci-cd.yml):
  pytest on every push/PR; deploy job (`Azure/functions-action`) gated to
  `main`, using a publish-profile secret placeholder (OIDC federated
  credentials preferred for production).
- **Azure DevOps** — [`azure-pipelines.yml`](azure-pipelines.yml): Test
  stage, then a Deploy stage with the `AzureFunctionApp@2` task.

## How this maps to the AI Solutions Architect role

| Role area | Where it shows up here |
|---|---|
| Azure Functions, App Services hosting model | `function_app.py` — Python v2 model, HTTP/blob/queue triggers; Linux Function App in `infra/main.bicep` |
| Azure Storage | Blob containers `incoming`/`processed`, queue `process-document` (Bicep + triggers) |
| Key Vault | Vault in Bicep; Key Vault **reference** app setting; `config.py` SDK read path |
| Entra ID, Managed Identities, RBAC | System-assigned identity; role assignments for Blob/Queue Data Contributor and Key Vault Secrets User; `DefaultAzureCredential` in `config.py` |
| CI/CD (Azure DevOps or GitHub Actions) | Both pipelines included, test-gated deploy to `main` |
| Logging, monitoring, operational controls | `telemetry.py` structured JSON events with correlation IDs (App Insights shapes); App Insights + Log Analytics in Bicep; KQL queries in the runbook |
| Document processing / business workflow automation | The five-stage pipeline; queue-based decoupling so intake scales independently of processing |
| Enterprise integration (REST APIs, data sources) | HTTP trigger intake; AI Search-shaped index records; secrets/config externalized |
| Production troubleshooting + documentation | [`docs/runbook.md`](docs/runbook.md) — deployment failures, RBAC, Key Vault references, networking/private endpoints, scaling/cold start, rollback |
| Python, backend services/APIs | FastAPI local harness + pure-Python pipeline, fully unit-tested |

## Demo limits

Read this before drawing conclusions about what is running where:

- **Nothing is deployed.** No Azure resources exist for this project; the
  Bicep and pipelines are deployment-ready patterns, not a live system.
- **Functions run locally via a harness.** `local_harness.py` (FastAPI)
  drives the same handlers the triggers call. Azure Functions Core Tools
  is not required, and the `azure.functions` import is guarded with a
  local shim so tests run without the SDK.
- **Key Vault access falls back to environment variables locally.**
  `config.get_secret()` only talks to Key Vault when `KEY_VAULT_URL` is
  set and the Azure SDK is installed; otherwise it reads env vars.
- **The Bicep is uncompiled.** It has not been validated with
  `az bicep build` (no Azure CLI in the demo environment). Treat it as a
  reviewed pattern to compile and test in a real subscription.
- **Telemetry goes to the console locally.** Events are structured JSON
  with correlation IDs in Application Insights shapes; nothing is sent
  to Application Insights from the local run.
- **Classification/summarization are local heuristics** (keyword rules,
  extractive summary), not model calls. The stage interfaces are where
  Azure OpenAI / AI Foundry would integrate.
- **The queue and result store are in-memory locally** (`store.py`),
  standing in for Storage Queue and the `processed` container.

## Repo structure

```
function_app.py          Azure Functions triggers (HTTP/blob/queue) + core handlers
local_harness.py         FastAPI harness: same workflow over HTTP, no Azure
pipeline/stages.py       extract → classify → summarize → entities → index record
config.py                Settings + Key Vault (managed identity) with env fallback
telemetry.py             Structured JSON events/metrics with correlation IDs
store.py                 In-memory queue + result store (local stand-ins)
host.json                Functions host config (App Insights sampling, timeout)
requirements.txt         Local demo + tests (no Azure SDK needed)
requirements-azure.txt   Azure deployment only (guarded imports)
local.settings.json.example  Local settings template (no secrets)
infra/main.bicep         Function App, Storage, Key Vault, App Insights, RBAC
infra/parameters.json    Deployment parameters (no secrets)
.github/workflows/ci-cd.yml  GitHub Actions: test → deploy (main only)
azure-pipelines.yml      Azure DevOps: Test stage → Deploy stage
docs/runbook.md          Production support runbook
tests/                   pytest suite (pipeline, harness, config/telemetry)
```
