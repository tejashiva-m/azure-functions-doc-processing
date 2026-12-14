// Document-processing Function App infrastructure.
//
// Deployment-ready pattern — NOT deployed by this repo, and not compiled
// in the demo environment (no Azure CLI). Review with `az bicep build`
// and deploy with `az deployment group create` in a real subscription.
//
// Identity model: the Function App uses a system-assigned managed
// identity (Entra ID). No storage keys or connection strings are placed
// in app settings; access is granted with Azure RBAC role assignments:
//   - Storage Blob Data Contributor   (incoming / processed containers)
//   - Storage Queue Data Contributor  (process-document queue)
//   - Key Vault Secrets User          (read secrets from the vault)
// App settings that hold secrets use Key Vault references, resolved by
// the platform using the same managed identity.

@description('Azure region for all resources.')
param location string = resourceGroup().location

@description('Short name prefix; resource names are derived from it.')
param namePrefix string = 'docproc'

@description('Python version for the Linux Function App.')
param pythonVersion string = '3.11'

@description('Tags applied to every resource.')
param tags object = {
  workload: 'document-processing'
  environment: 'demo'
}

var suffix = uniqueString(resourceGroup().id)
var storageAccountName = toLower('${namePrefix}st${suffix}')
var functionAppName = '${namePrefix}-func-${suffix}'
var hostingPlanName = '${namePrefix}-plan-${suffix}'
var keyVaultName = '${namePrefix}-kv-${suffix}'
var logAnalyticsName = '${namePrefix}-law-${suffix}'
var appInsightsName = '${namePrefix}-ai-${suffix}'

// Built-in Azure RBAC role definition IDs.
var storageBlobDataContributor = 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
var storageQueueDataContributor = '974c5e8b-45b9-4653-ba55-5f855dd0fb88'
var keyVaultSecretsUser = '4633458b-17de-408a-b874-0445c86b69e6'

// ---------------------------------------------------------------------------
// Observability: Log Analytics + Application Insights
// ---------------------------------------------------------------------------

resource logAnalytics 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: logAnalyticsName
  location: location
  tags: tags
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
  }
}

resource appInsights 'Microsoft.Insights/components@2020-02-02' = {
  name: appInsightsName
  location: location
  tags: tags
  kind: 'web'
  properties: {
    Application_Type: 'web'
    WorkspaceResourceId: logAnalytics.id
  }
}

// ---------------------------------------------------------------------------
// Storage: blob containers (incoming/processed) + queue (process-document)
// ---------------------------------------------------------------------------

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageAccountName
  location: location
  tags: tags
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    minimumTlsVersion: 'TLS1_2'
    allowBlobPublicAccess: false
    supportsHttpsTrafficOnly: true
    // Shared-key access can be disabled once every client (including the
    // Functions host) is on identity-based connections; left enabled
    // here because AzureWebJobsStorage identity support must be wired
    // and validated per environment first. See docs/runbook.md.
    allowSharedKeyAccess: true
  }
}

resource blobService 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource incomingContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: 'incoming'
  properties: { publicAccess: 'None' }
}

resource processedContainer 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobService
  name: 'processed'
  properties: { publicAccess: 'None' }
}

resource queueService 'Microsoft.Storage/storageAccounts/queueServices@2023-05-01' = {
  parent: storage
  name: 'default'
}

resource processQueue 'Microsoft.Storage/storageAccounts/queueServices/queues@2023-05-01' = {
  parent: queueService
  name: 'process-document'
}

// ---------------------------------------------------------------------------
// Key Vault (RBAC permission model, no access policies)
// ---------------------------------------------------------------------------

resource keyVault 'Microsoft.KeyVault/vaults@2023-07-01' = {
  name: keyVaultName
  location: location
  tags: tags
  properties: {
    tenantId: subscription().tenantId
    sku: { family: 'A', name: 'standard' }
    enableRbacAuthorization: true
    enableSoftDelete: true
    softDeleteRetentionInDays: 7
  }
}

// Placeholder secret so the Key Vault reference below resolves; replace
// the value out of band (portal/CLI) — never commit a real secret.
resource searchApiKeySecret 'Microsoft.KeyVault/vaults/secrets@2023-07-01' = {
  parent: keyVault
  name: 'search-api-key'
  properties: {
    value: 'REPLACE-ME'
  }
}

// ---------------------------------------------------------------------------
// Function App: Linux, Python, system-assigned managed identity
// ---------------------------------------------------------------------------

resource hostingPlan 'Microsoft.Web/serverfarms@2023-12-01' = {
  name: hostingPlanName
  location: location
  tags: tags
  kind: 'linux'
  sku: { name: 'Y1', tier: 'Dynamic' } // Consumption plan
  properties: { reserved: true }
}

resource functionApp 'Microsoft.Web/sites@2023-12-01' = {
  name: functionAppName
  location: location
  tags: tags
  kind: 'functionapp,linux'
  identity: { type: 'SystemAssigned' }
  properties: {
    serverFarmId: hostingPlan.id
    httpsOnly: true
    siteConfig: {
      linuxFxVersion: 'PYTHON|${pythonVersion}'
      ftpsState: 'Disabled'
      minTlsVersion: '1.2'
      appSettings: [
        { name: 'AzureWebJobsStorage', value: 'DefaultEndpointsProtocol=https;AccountName=${storage.name};EndpointSuffix=${environment().suffixes.storage}' }
        { name: 'FUNCTIONS_EXTENSION_VERSION', value: '~4' }
        { name: 'FUNCTIONS_WORKER_RUNTIME', value: 'python' }
        { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: appInsights.properties.ConnectionString }
        { name: 'STORAGE_ACCOUNT_NAME', value: storage.name }
        { name: 'INCOMING_CONTAINER', value: 'incoming' }
        { name: 'PROCESSED_CONTAINER', value: 'processed' }
        { name: 'PROCESS_QUEUE', value: 'process-document' }
        { name: 'KEY_VAULT_URL', value: keyVault.properties.vaultUri }
        // Key Vault reference: resolved by the platform via the managed
        // identity (needs Key Vault Secrets User, assigned below).
        { name: 'SEARCH_API_KEY', value: '@Microsoft.KeyVault(SecretUri=${searchApiKeySecret.properties.secretUri})' }
      ]
    }
  }
}

// ---------------------------------------------------------------------------
// RBAC role assignments for the Function App's managed identity
// ---------------------------------------------------------------------------

resource blobRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, functionApp.id, storageBlobDataContributor)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions', storageBlobDataContributor)
    principalId: functionApp.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource queueRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, functionApp.id, storageQueueDataContributor)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions', storageQueueDataContributor)
    principalId: functionApp.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

resource keyVaultRoleAssignment 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(keyVault.id, functionApp.id, keyVaultSecretsUser)
  scope: keyVault
  properties: {
    roleDefinitionId: subscriptionResourceId(
      'Microsoft.Authorization/roleDefinitions', keyVaultSecretsUser)
    principalId: functionApp.identity.principalId
    principalType: 'ServicePrincipal'
  }
}

// ---------------------------------------------------------------------------
// Outputs (names/URIs only — no secrets)
// ---------------------------------------------------------------------------

output functionAppName string = functionApp.name
output functionAppHostname string = functionApp.properties.defaultHostName
output storageAccountName string = storage.name
output keyVaultUri string = keyVault.properties.vaultUri
output appInsightsName string = appInsights.name
