# Production Support Runbook — Document Processing Function App

Operational guide for the Azure Functions document-processing workload
(HTTP/blob/queue triggers → pipeline → result records). Written for the
deployment described by `infra/main.bicep`; adapt names per environment.

## System at a glance

| Component | Detail |
|---|---|
| Function App | Linux, Python, Consumption plan, system-assigned managed identity |
| Intake | `POST /api/documents` (function-key auth), blob uploads to `incoming/` |
| Queue | Storage Queue `process-document` (decouples intake from processing) |
| Output | Result records in `processed/` container; AI Search index records |
| Secrets | Key Vault (RBAC model); app settings use Key Vault references |
| Telemetry | Application Insights + Log Analytics; correlation ID per document |

First checks for any incident: Function App **Overview** (state, recent
deployments), **Log stream**, Application Insights **Failures** blade,
and queue depth (`process-document` message count in the storage account).

## Deployment failures

- **Pipeline deploy step fails with 401/403.** Publish profile expired or
  the service connection lost rights. Regenerate the publish profile
  (Function App → Overview → *Get publish profile*) and update the
  pipeline secret; for Azure DevOps, verify the ARM service connection
  still has Contributor on the resource group. Prefer OIDC federated
  credentials over long-lived publish profiles.
- **Deploy succeeds but functions don't appear / 404 on `/api/documents`.**
  Usually a packaging issue: `host.json` or `function_app.py` missing
  from the zip root, or `.python_packages` not built for the target
  Python version. Check **App files** in the portal and the deployment
  log (Deployment Center → Logs). Confirm `FUNCTIONS_WORKER_RUNTIME=python`
  and `FUNCTIONS_EXTENSION_VERSION=~4`.
- **"Worker was unable to load" / module import errors.** A dependency in
  `requirements-azure.txt` failed to install or is incompatible with the
  Linux image. Rebuild the package in CI (don't hand-zip from a laptop),
  pin versions, and check the host logs in App Insights (`traces`).
- **Bicep deployment errors.** Run `az bicep build` locally first, then
  `az deployment group what-if` before applying. Common causes: name
  collisions (storage/Key Vault names are globally unique), quota on the
  Consumption plan, and RBAC propagation delay (see below).

## Permission / RBAC troubleshooting

The Function App's managed identity needs exactly three data-plane roles
(assigned in Bicep):

- **Storage Blob Data Contributor** on the storage account
- **Storage Queue Data Contributor** on the storage account
- **Key Vault Secrets User** on the vault

Symptoms and fixes:

- **`AuthorizationPermissionMismatch` / 403 from blob or queue calls.**
  Role assignment missing or scoped to the wrong resource. Verify under
  storage account → **Access control (IAM) → Role assignments**, filtered
  to the Function App's principal ID. Note RBAC changes can take several
  minutes to propagate — wait and retry before changing anything else.
- **Queue trigger never fires but messages accumulate.** The host polls
  with `AzureWebJobsStorage`; if that connection is identity-based, the
  identity also needs **Storage Queue Data Contributor** (and Blob Data
  Owner for host bookkeeping in some configurations). Check host logs for
  listener errors.
- **Key Vault `Forbidden` on secret read.** Vault must use the **RBAC
  permission model** (not access policies) for the Secrets User role to
  apply — Bicep sets `enableRbacAuthorization: true`. Confirm no firewall
  rule is blocking the Function App (see Networking).
- **403 after disabling shared-key access.** Only disable
  `allowSharedKeyAccess` after every client — host, triggers, SDK calls —
  is verified on identity-based connections, or intake stops.

## Key Vault reference errors

App settings like
`@Microsoft.KeyVault(SecretUri=https://…/secrets/search-api-key/…)`
show a status in **Configuration → Application settings**:

- **"Key Vault reference was not able to be resolved"** — check, in order:
  1. Managed identity has **Key Vault Secrets User** on that vault.
  2. Secret exists and is enabled (a deleted/soft-deleted secret with the
     same name blocks recreation until purged or recovered).
  3. Vault firewall allows the Function App (public access setting or
     private endpoint + DNS, below).
  4. The reference URI is versionless or points at an existing version.
- After fixing, **restart the Function App** — references are resolved at
  startup and periodically thereafter, not instantly.
- Rotate secrets by adding a new secret version; versionless references
  pick it up on the next refresh/restart. Never paste a real secret into
  Bicep parameters, pipeline variables in plain text, or git.

## Networking / private endpoint checks

- If storage/Key Vault are locked down with firewalls or private
  endpoints, the Function App needs **VNet integration** (requires a
  Premium/Dedicated plan — Consumption does not support it) and private
  DNS zones (`privatelink.blob.core.windows.net`,
  `privatelink.queue.core.windows.net`, `privatelink.vaultcore.azure.net`)
  linked to the VNet.
- Diagnose with **Diagnose and solve problems → Networking** on the
  Function App, and `nslookup <account>.blob.core.windows.net` from the
  app's SSH/console (Premium plans) — it should resolve to a private IP.
- A common trap: firewall rules allow the developer's IP but not Azure
  services, so portal browsing works while the Function App gets 403s.
  Check "Allow Azure services on the trusted services list" deliberately,
  not by default.

## Scaling and cold start

- Consumption plan scales on queue depth; a growing `process-document`
  backlog with flat instance count usually means downstream throttling
  (storage/AI Search) or per-instance concurrency limits. Check
  `host.json` queue settings (`batchSize`, `newBatchThreshold`) before
  raising plan size.
- **Poison messages:** after 5 failed attempts (default
  `maxDequeueCount`), messages move to `process-document-poison`.
  Inspect, fix the cause (often a malformed document), then requeue
  manually — never bulk-requeue blindly.
- **Cold starts** show as latency spikes on the first request after idle.
  Mitigations: keep imports light, avoid heavy work at module load, use
  Premium plan with pre-warmed instances for latency-sensitive intake,
  and keep the HTTP trigger thin (enqueue and return 202 — already the
  design here).
- **Timeouts:** Consumption caps execution at 10 minutes (default 5,
  set in `host.json`). Long documents should be chunked or moved to a
  Durable Functions orchestration rather than raising the timeout.

## Monitoring queries (KQL, Application Insights / Log Analytics)

Failed requests in the last hour:

```kusto
requests
| where timestamp > ago(1h) and success == false
| project timestamp, name, resultCode, duration, operation_Id
| order by timestamp desc
```

Documents processed per category (custom event from `telemetry.py`):

```kusto
customEvents
| where timestamp > ago(24h) and name == "DocumentProcessed"
| extend category = tostring(customDimensions.category)
| summarize documents = count(),
            avgConfidence = avg(todouble(customMeasurements.confidence))
  by category
```

Trace one document end to end by correlation ID:

```kusto
union requests, traces, customEvents, exceptions
| where operation_Id == "<correlation-id>"
| order by timestamp asc
```

Queue-processing latency trend (custom metric):

```kusto
customMetrics
| where timestamp > ago(6h) and name == "queueDepth"
| summarize avg(value), max(value) by bin(timestamp, 15m)
```

Set alerts on: failure rate > 5% over 15 min, poison-queue message
count > 0, queue depth sustained above threshold, and Key Vault
reference resolution failures (platform logs).

## Rollback steps

1. **Code rollback:** redeploy the previous known-good package — re-run
   the pipeline from the last green commit/tag, or swap deployment slots
   if using Premium plan with a staging slot (preferred: deploy to
   staging, smoke-test `POST /api/documents`, then swap).
2. **Config rollback:** app-setting changes are not versioned by default;
   keep them in Bicep so a redeploy restores them. Note the previous
   values in the change record before editing in the portal.
3. **Infrastructure rollback:** Bicep is declarative — revert the template
   change in git and redeploy; use `what-if` to confirm the diff.
   Role assignments and containers are additive-safe; deleting a storage
   account or vault is not — soft delete (Key Vault) and blob soft
   delete should stay enabled.
4. **Data:** result records are idempotent per document ID
   (`mergeOrUpload`), so reprocessing after a rollback is safe. Drain or
   pause the queue trigger (disable the function) before rolling back if
   the bad version is corrupting output, then requeue poison messages
   once fixed.
5. After any rollback, verify: `/api/documents` returns 202, a test
   document reaches `processed/`, and the `DocumentProcessed` event
   appears in App Insights.
