// foundry.bicep — Microsoft Foundry account + project + model deployments.
//
// Uses the unified Cognitive Services AIServices kind with project-level
// support (`allowProjectManagement: true`) which is the modern Foundry
// shape. The project endpoint URL pattern is:
//
//   https://<account>.services.ai.azure.com/api/projects/<projectName>
//
// Two model deployments are created on the parent account:
//   - chat model       (e.g., gpt-4.1)        — InventoryConcierge / AnalyticsAdvisor
//   - reasoning model  (e.g., gpt-4.1-mini)   — exposed as chain-of-thought UI
//
// Both deployments use the GlobalStandard SKU. If a region doesn't have
// quota for these models, swap them via `azd env set CHAT_MODEL_NAME ...`.

param location string
param tags object
param accountName string
param projectName string

param chatModelName string
param chatModelCapacity int

param reasoningModelName string
param reasoningModelCapacity int

@description('Embedding model used by AI Search index (knowledge/upload_to_search.py).')
param embeddingModelName string = 'text-embedding-3-small'
@description('Throughput (in thousands of tokens / minute) for the embedding deployment.')
param embeddingModelCapacity int = 50

resource foundry 'Microsoft.CognitiveServices/accounts@2025-06-01' = {
  name: accountName
  location: location
  tags: tags
  kind: 'AIServices'
  sku: { name: 'S0' }
  identity: { type: 'SystemAssigned' }
  properties: {
    customSubDomainName: accountName
    allowProjectManagement: true
    publicNetworkAccess: 'Enabled'
    disableLocalAuth: false
  }
}

resource project 'Microsoft.CognitiveServices/accounts/projects@2025-06-01' = {
  parent: foundry
  name: projectName
  location: location
  identity: { type: 'SystemAssigned' }
  properties: {}
}

resource chatModel 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = {
  parent: foundry
  name: chatModelName
  sku: {
    name: 'GlobalStandard'
    capacity: chatModelCapacity
  }
  properties: {
    model: {
      format: 'OpenAI'
      name: chatModelName
    }
    versionUpgradeOption: 'OnceCurrentVersionExpired'
    raiPolicyName: 'Microsoft.DefaultV2'
  }
}

// Reasoning model — declared with dependsOn so we don't try to create
// two deployments concurrently on the same account (which Foundry rejects).
resource reasoningModel 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = {
  parent: foundry
  name: reasoningModelName
  sku: {
    name: 'GlobalStandard'
    capacity: reasoningModelCapacity
  }
  properties: {
    model: {
      format: 'OpenAI'
      name: reasoningModelName
    }
    versionUpgradeOption: 'OnceCurrentVersionExpired'
    raiPolicyName: 'Microsoft.DefaultV2'
  }
  dependsOn: [
    chatModel
  ]
}

// Embedding model — used by knowledge/upload_to_search.py to vectorize
// the policy markdown corpus before pushing to AI Search.
resource embeddingModel 'Microsoft.CognitiveServices/accounts/deployments@2025-06-01' = {
  parent: foundry
  name: embeddingModelName
  sku: {
    name: 'GlobalStandard'
    capacity: embeddingModelCapacity
  }
  properties: {
    model: {
      format: 'OpenAI'
      name: embeddingModelName
    }
    versionUpgradeOption: 'OnceCurrentVersionExpired'
    raiPolicyName: 'Microsoft.DefaultV2'
  }
  dependsOn: [
    reasoningModel
  ]
}

output accountName string = foundry.name
output accountId string = foundry.id
output accountPrincipalId string = foundry.identity.principalId
output projectName string = project.name
output projectPrincipalId string = project.identity.principalId
// e.g. https://fasc-foundry-xxxx.services.ai.azure.com/api/projects/agents
output projectEndpoint string = '${foundry.properties.endpoint}api/projects/${project.name}'
