// =====================================================================
// _resources.bicep — RG-scoped orchestrator
// =====================================================================
// All real resource creation lives in the per-component modules under
// ./modules/. This file just wires them together and forwards outputs.
// =====================================================================

targetScope = 'resourceGroup'

param environmentName string
param location string
param tags object
param principalId string
param provisionDatabricks bool
param chatModelName string
param reasoningModelName string
param chatModelCapacity int
param reasoningModelCapacity int

// Optional pass-through wiring backfilled into the backend container app.
param databricksHost string = ''
param databricksWarehouseId string = ''
param databricksCatalog string = 'contoso_logistics'
param databricksSchema string = 'operational'
param fabricWorkspaceId string = ''
param fabricDataAgentId string = ''

// Stable resource token for naming. azd recommends 13-char unique string.
var resourceToken = toLower(uniqueString(subscription().id, environmentName, location))
var prefix = 'fasc' // foundry agents supply chain — stays under naming limits

// ---------------------------------------------------------------------
// Observability
// ---------------------------------------------------------------------

module insights 'insights.bicep' = {
  name: 'insights'
  params: {
    location: location
    tags: tags
    logAnalyticsName: '${prefix}-law-${resourceToken}'
    appInsightsName: '${prefix}-ai-${resourceToken}'
  }
}

// ---------------------------------------------------------------------
// Storage (knowledge container + Foundry/Search assets)
// ---------------------------------------------------------------------

module storage 'storage.bicep' = {
  name: 'storage'
  params: {
    location: location
    tags: tags
    storageAccountName: toLower('${prefix}st${resourceToken}')
  }
}

// ---------------------------------------------------------------------
// Azure AI Search (PolicyAdvisor index)
// ---------------------------------------------------------------------

module search 'search.bicep' = {
  name: 'search'
  params: {
    location: location
    tags: tags
    searchServiceName: '${prefix}-search-${resourceToken}'
  }
}

// ---------------------------------------------------------------------
// Foundry account + project + model deployments
// ---------------------------------------------------------------------

module foundry 'foundry.bicep' = {
  name: 'foundry'
  params: {
    location: location
    tags: tags
    accountName: '${prefix}-foundry-${resourceToken}'
    projectName: 'agents'
    chatModelName: chatModelName
    chatModelCapacity: chatModelCapacity
    reasoningModelName: reasoningModelName
    reasoningModelCapacity: reasoningModelCapacity
  }
}

// ---------------------------------------------------------------------
// Event Grid topic for IoT low-stock events
// ---------------------------------------------------------------------

module eventGrid 'eventgrid.bicep' = {
  name: 'eventGrid'
  params: {
    location: location
    tags: tags
    topicName: '${prefix}-egt-${resourceToken}'
  }
}

// ---------------------------------------------------------------------
// Optional Databricks workspace (gated by parameter)
// ---------------------------------------------------------------------

module databricks 'databricks.bicep' = if (provisionDatabricks) {
  name: 'databricks'
  params: {
    location: location
    tags: tags
    workspaceName: '${prefix}-dbx-${resourceToken}'
    managedResourceGroupName: '${prefix}-dbx-mrg-${resourceToken}'
  }
}

// ---------------------------------------------------------------------
// Container Registry + Container Apps environment + backend/frontend
// ---------------------------------------------------------------------

module containerApps 'containerapp.bicep' = {
  name: 'containerApps'
  params: {
    location: location
    tags: tags
    containerRegistryName: toLower('${prefix}acr${resourceToken}')
    containerAppsEnvName: '${prefix}-cae-${resourceToken}'
    backendAppName: '${prefix}-backend-${resourceToken}'
    frontendAppName: '${prefix}-frontend-${resourceToken}'
    logAnalyticsCustomerId: insights.outputs.logAnalyticsCustomerId
    logAnalyticsSharedKey: insights.outputs.logAnalyticsSharedKey
    appInsightsConnectionString: insights.outputs.connectionString
    foundryEndpoint: foundry.outputs.projectEndpoint
    foundryAccountName: foundry.outputs.accountName
    foundryProjectName: foundry.outputs.projectName
    chatModelName: chatModelName
    reasoningModelName: reasoningModelName
    searchEndpoint: search.outputs.endpoint
    searchServiceName: search.outputs.name
    storageAccountName: storage.outputs.name
    knowledgeContainerName: storage.outputs.knowledgeContainerName
    eventGridTopicEndpoint: eventGrid.outputs.endpoint
    eventGridTopicName: eventGrid.outputs.name
    // Pass through optional Databricks + Fabric env vars; they're empty
    // on the first deploy and get backfilled on the next `azd up` once
    // the postprovision hook has populated the azd environment.
    databricksHost: provisionDatabricks ? databricks!.outputs.workspaceUrl : databricksHost
    databricksWarehouseId: databricksWarehouseId
    databricksCatalog: databricksCatalog
    databricksSchema: databricksSchema
    fabricWorkspaceId: fabricWorkspaceId
    fabricDataAgentId: fabricDataAgentId
  }
}

// ---------------------------------------------------------------------
// RBAC — grant the backend's managed identity what it needs to call
// Foundry, Azure AI Search, Storage, and pull from ACR. Also grant the
// human deployer identity the same data-plane roles so they can run
// scripts/postprovision and the local CLI tools.
// ---------------------------------------------------------------------

var roles = {
  cognitiveServicesUser:     'a97b65f3-24c7-4388-baec-2e87135dc908'
  cognitiveServicesOpenAIUser: '5e0bd9bd-7b93-4f28-af87-19fc36ad61bd'
  azureAIDeveloper:          '64702f94-c441-49e6-a78b-ef80e0188fee'
  searchIndexDataContributor:'8ebe5a00-799e-43f5-93ac-243d3dce84a7'
  searchServiceContributor:  '7ca78c08-252a-4471-8644-bb5ff32d4ba0'
  storageBlobDataContributor:'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  acrPull:                   '7f951dda-4ed3-4680-a7ca-43fe172d538d'
}

// Backend MI roles
module rbacBackendFoundry 'rbac.bicep' = {
  name: 'rbac-backend-foundry'
  params: {
    principalId: containerApps.outputs.backendPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roles.cognitiveServicesUser
    scopeName: foundry.outputs.accountName
    scopeKind: 'foundry'
  }
}

module rbacBackendOpenAI 'rbac.bicep' = {
  name: 'rbac-backend-openai'
  params: {
    principalId: containerApps.outputs.backendPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roles.cognitiveServicesOpenAIUser
    scopeName: foundry.outputs.accountName
    scopeKind: 'foundry'
  }
}

module rbacBackendAIDev 'rbac.bicep' = {
  name: 'rbac-backend-aidev'
  params: {
    principalId: containerApps.outputs.backendPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roles.azureAIDeveloper
    scopeName: foundry.outputs.accountName
    scopeKind: 'foundry'
  }
}

module rbacBackendSearch 'rbac.bicep' = {
  name: 'rbac-backend-search'
  params: {
    principalId: containerApps.outputs.backendPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roles.searchIndexDataContributor
    scopeName: search.outputs.name
    scopeKind: 'search'
  }
}

module rbacBackendStorage 'rbac.bicep' = {
  name: 'rbac-backend-storage'
  params: {
    principalId: containerApps.outputs.backendPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roles.storageBlobDataContributor
    scopeName: storage.outputs.name
    scopeKind: 'storage'
  }
}

module rbacBackendAcr 'rbac.bicep' = {
  name: 'rbac-backend-acr'
  params: {
    principalId: containerApps.outputs.backendPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roles.acrPull
    scopeName: containerApps.outputs.containerRegistryName
    scopeKind: 'acr'
  }
}

module rbacFrontendAcr 'rbac.bicep' = {
  name: 'rbac-frontend-acr'
  params: {
    principalId: containerApps.outputs.frontendPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roles.acrPull
    scopeName: containerApps.outputs.containerRegistryName
    scopeKind: 'acr'
  }
}

// Foundry MI roles — required for hosted PromptAgent (PolicyAdvisor) to call AI Search
// via the AAD connection. The Foundry account's system-assigned MI is what's used at
// runtime when the agent invokes its built-in AzureAISearchTool.
module rbacFoundrySearchData 'rbac.bicep' = {
  name: 'rbac-foundry-search-data'
  params: {
    principalId: foundry.outputs.accountPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roles.searchIndexDataContributor
    scopeName: search.outputs.name
    scopeKind: 'search'
  }
}

module rbacFoundrySearchService 'rbac.bicep' = {
  name: 'rbac-foundry-search-svc'
  params: {
    principalId: foundry.outputs.accountPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roles.searchServiceContributor
    scopeName: search.outputs.name
    scopeKind: 'search'
  }
}

// Foundry project MI also gets data access — some Foundry endpoints execute under the
// project's MI rather than the account's MI depending on connection configuration.
// The built-in AzureAISearchTool requires BOTH Search Index Data Reader AND
// Search Service Contributor on the project MI.
module rbacProjectSearchData 'rbac.bicep' = {
  name: 'rbac-project-search-data'
  params: {
    principalId: foundry.outputs.projectPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roles.searchIndexDataContributor
    scopeName: search.outputs.name
    scopeKind: 'search'
  }
}

module rbacProjectSearchService 'rbac.bicep' = {
  name: 'rbac-project-search-svc'
  params: {
    principalId: foundry.outputs.projectPrincipalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roles.searchServiceContributor
    scopeName: search.outputs.name
    scopeKind: 'search'
  }
}

// Search service MI needs to call the embedding deployment for query-time
// vectorization (integrated vectorizer in the policy index).
module rbacSearchOpenAI 'rbac.bicep' = {
  name: 'rbac-search-openai'
  params: {
    principalId: search.outputs.principalId
    principalType: 'ServicePrincipal'
    roleDefinitionId: roles.cognitiveServicesOpenAIUser
    scopeName: foundry.outputs.accountName
    scopeKind: 'foundry'
  }
}

// Human deployer roles (skipped if azd didn't pass principalId — e.g., CI/CD with SP)
module rbacUserFoundry 'rbac.bicep' = if (!empty(principalId)) {
  name: 'rbac-user-foundry'
  params: {
    principalId: principalId
    principalType: 'User'
    roleDefinitionId: roles.cognitiveServicesUser
    scopeName: foundry.outputs.accountName
    scopeKind: 'foundry'
  }
}

module rbacUserAIDev 'rbac.bicep' = if (!empty(principalId)) {
  name: 'rbac-user-aidev'
  params: {
    principalId: principalId
    principalType: 'User'
    roleDefinitionId: roles.azureAIDeveloper
    scopeName: foundry.outputs.accountName
    scopeKind: 'foundry'
  }
}

module rbacUserSearch 'rbac.bicep' = if (!empty(principalId)) {
  name: 'rbac-user-search'
  params: {
    principalId: principalId
    principalType: 'User'
    roleDefinitionId: roles.searchServiceContributor
    scopeName: search.outputs.name
    scopeKind: 'search'
  }
}

module rbacUserSearchData 'rbac.bicep' = if (!empty(principalId)) {
  name: 'rbac-user-search-data'
  params: {
    principalId: principalId
    principalType: 'User'
    roleDefinitionId: roles.searchIndexDataContributor
    scopeName: search.outputs.name
    scopeKind: 'search'
  }
}

module rbacUserStorage 'rbac.bicep' = if (!empty(principalId)) {
  name: 'rbac-user-storage'
  params: {
    principalId: principalId
    principalType: 'User'
    roleDefinitionId: roles.storageBlobDataContributor
    scopeName: storage.outputs.name
    scopeKind: 'storage'
  }
}

// ---------------------------------------------------------------------
// Outputs surfaced to main.bicep
// ---------------------------------------------------------------------

output foundryProjectEndpoint string = foundry.outputs.projectEndpoint
output foundryAccountName string = foundry.outputs.accountName
output foundryProjectName string = foundry.outputs.projectName

output searchServiceName string = search.outputs.name
output searchEndpoint string = search.outputs.endpoint
output searchIndexName string = 'contoso-policies'

output storageAccountName string = storage.outputs.name
output knowledgeContainerName string = storage.outputs.knowledgeContainerName

output appInsightsConnectionString string = insights.outputs.connectionString

output eventGridTopicName string = eventGrid.outputs.name
output eventGridTopicEndpoint string = eventGrid.outputs.endpoint

output containerRegistryName string = containerApps.outputs.containerRegistryName
output containerRegistryLoginServer string = containerApps.outputs.containerRegistryLoginServer
output containerAppsEnvName string = containerApps.outputs.containerAppsEnvName
output backendUrl string = containerApps.outputs.backendUrl
output frontendUrl string = containerApps.outputs.frontendUrl
output backendPrincipalId string = containerApps.outputs.backendPrincipalId

output databricksHost string = provisionDatabricks ? databricks!.outputs.workspaceUrl : ''
output databricksWarehouseId string = ''
