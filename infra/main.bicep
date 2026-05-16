// =====================================================================
// Foundry Agents Supply Chain — top-level subscription-scoped template
// =====================================================================
//
// This is the entry point for `azd up`. It:
//   1. Creates a resource group named rg-<environmentName>
//   2. Calls modules/_resources.bicep at RG scope, which provisions
//      every Azure resource the app needs.
//
// Customer can edit the module flags (provisionDatabricks, etc.) in
// main.parameters.json or via `azd env set`.
//
// Region notes
// ------------
// Foundry projects + AI Search + Container Apps are available in many
// regions. The default `eastus2` is a safe choice. If you change it,
// also pick a region that has capacity for the model deployments below.
// =====================================================================

targetScope = 'subscription'

@minLength(1)
@maxLength(64)
@description('Name of the azd environment (used to namespace every resource).')
param environmentName string

@minLength(1)
@description('Azure region for all resources.')
param location string = 'eastus2'

@description('Principal ID of the human user running `azd up`. Set automatically by azd; used to grant data-plane RBAC on the dev box.')
param principalId string = ''

@description('Provision a new Databricks workspace + serverless SQL warehouse. Set false to BYO Databricks (recommended for cost-conscious demos).')
param provisionDatabricks bool = false

// ---------------------------------------------------------------------
// Foundry model deployments (override via azd env set if you want
// different models or capacities).
// ---------------------------------------------------------------------
@description('Primary chat model (used by the in-process agents).')
param chatModelName string = 'gpt-4.1'

@description('Reasoning model (used to expose chain-of-thought in the chat UI).')
param reasoningModelName string = 'gpt-4.1-mini'

@description('Capacity (TPM in thousands) for the chat model deployment.')
param chatModelCapacity int = 50

@description('Capacity (TPM in thousands) for the reasoning model deployment.')
param reasoningModelCapacity int = 50

// ---------------------------------------------------------------------
// Databricks runtime wiring (empty on first provision; backfilled by the
// postprovision hook once the SQL warehouse exists).
// ---------------------------------------------------------------------
@description('Databricks workspace URL. Auto-populated from the workspace output when provisionDatabricks=true; can be overridden to bring your own workspace.')
param databricksHost string = ''

@description('Databricks SQL warehouse ID. Created by scripts/bootstrap_databricks.py during postprovision; persisted to azd env so it flows through here on subsequent runs.')
param databricksWarehouseId string = ''

@description('Databricks catalog used by the seed loader and tools.')
param databricksCatalog string = 'contoso_logistics'

@description('Databricks schema used by the operational tables.')
param databricksSchema string = 'operational'

// ---------------------------------------------------------------------
// Fabric Data Agent runtime wiring (always manual — set via `azd env set`
// after creating the Data Agent in the Fabric portal).
// ---------------------------------------------------------------------
@description('Fabric workspace ID hosting the Lakehouse + Data Agent (manual).')
param fabricWorkspaceId string = ''

@description('Fabric Data Agent ID (manual).')
param fabricDataAgentId string = ''

// ---------------------------------------------------------------------
// Resource group + delegation to the RG-scoped module
// ---------------------------------------------------------------------

var resourceGroupName = 'rg-${environmentName}'
var tags = {
  'azd-env-name': environmentName
}

resource rg 'Microsoft.Resources/resourceGroups@2024-03-01' = {
  name: resourceGroupName
  location: location
  tags: tags
}

module resources 'modules/_resources.bicep' = {
  name: 'resources'
  scope: rg
  params: {
    environmentName: environmentName
    location: location
    tags: tags
    principalId: principalId
    provisionDatabricks: provisionDatabricks
    chatModelName: chatModelName
    reasoningModelName: reasoningModelName
    chatModelCapacity: chatModelCapacity
    reasoningModelCapacity: reasoningModelCapacity
    databricksHost: databricksHost
    databricksWarehouseId: databricksWarehouseId
    databricksCatalog: databricksCatalog
    databricksSchema: databricksSchema
    fabricWorkspaceId: fabricWorkspaceId
    fabricDataAgentId: fabricDataAgentId
  }
}

// ---------------------------------------------------------------------
// Outputs — surfaced by azd as environment variables that the app and
// postprovision script consume. Keep these names stable.
// ---------------------------------------------------------------------

output AZURE_LOCATION string = location
output AZURE_RESOURCE_GROUP string = rg.name
output AZURE_TENANT_ID string = subscription().tenantId
output AZURE_SUBSCRIPTION_ID string = subscription().subscriptionId

// Foundry / Cognitive Services
output AZURE_AI_PROJECT_ENDPOINT string = resources.outputs.foundryProjectEndpoint
output AZURE_AI_MODEL_DEPLOYMENT_NAME string = chatModelName
output AZURE_AI_REASONING_MODEL_DEPLOYMENT_NAME string = reasoningModelName
output AZURE_FOUNDRY_ACCOUNT_NAME string = resources.outputs.foundryAccountName
output AZURE_FOUNDRY_PROJECT_NAME string = resources.outputs.foundryProjectName

// Azure AI Search (PolicyAdvisor knowledge index)
output AZURE_SEARCH_SERVICE_NAME string = resources.outputs.searchServiceName
output AZURE_SEARCH_ENDPOINT string = resources.outputs.searchEndpoint
output POLICY_SEARCH_INDEX_NAME string = resources.outputs.searchIndexName

// Storage (knowledge source blobs + state)
output AZURE_STORAGE_ACCOUNT_NAME string = resources.outputs.storageAccountName
output AZURE_KNOWLEDGE_CONTAINER_NAME string = resources.outputs.knowledgeContainerName

// App Insights / Log Analytics
output APPLICATIONINSIGHTS_CONNECTION_STRING string = resources.outputs.appInsightsConnectionString

// Event Grid (IoT low-stock topic)
output EVENT_GRID_TOPIC_NAME string = resources.outputs.eventGridTopicName
output EVENT_GRID_TOPIC_ENDPOINT string = resources.outputs.eventGridTopicEndpoint

// Container Registry (azd uses these to push the images)
output AZURE_CONTAINER_REGISTRY_NAME string = resources.outputs.containerRegistryName
output AZURE_CONTAINER_REGISTRY_ENDPOINT string = resources.outputs.containerRegistryLoginServer

// Container Apps environment
output AZURE_CONTAINER_APPS_ENVIRONMENT_NAME string = resources.outputs.containerAppsEnvName

// Backend + frontend public URLs
output BACKEND_URL string = resources.outputs.backendUrl
output FRONTEND_URL string = resources.outputs.frontendUrl

// Backend Container App managed-identity principalId (used by postprovision
// hooks that need to grant the MI access to data-plane services like
// Databricks workspaces, which only support SCIM-style user/SP enrollment).
output BACKEND_PRINCIPAL_ID string = resources.outputs.backendPrincipalId

// Optional Databricks (only set when provisionDatabricks=true)
output DATABRICKS_HOST string = resources.outputs.databricksHost
output DATABRICKS_WAREHOUSE_ID string = resources.outputs.databricksWarehouseId
