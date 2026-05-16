// rbac.bicep — Generic role assignment helper.
//
// Bicep can't conditionally pick the `scope:` for a roleAssignment based
// on a string param, so we use one of three `existing` lookups (foundry
// | search | storage | acr) and only one is referenced at a time.

param principalId string
@allowed([
  'User'
  'Group'
  'ServicePrincipal'
])
param principalType string
param roleDefinitionId string
param scopeName string
@allowed([
  'foundry'
  'search'
  'storage'
  'acr'
])
param scopeKind string

resource foundry 'Microsoft.CognitiveServices/accounts@2024-10-01' existing = if (scopeKind == 'foundry') {
  name: scopeName
}

resource search 'Microsoft.Search/searchServices@2024-03-01-preview' existing = if (scopeKind == 'search') {
  name: scopeName
}

resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' existing = if (scopeKind == 'storage') {
  name: scopeName
}

resource acr 'Microsoft.ContainerRegistry/registries@2023-11-01-preview' existing = if (scopeKind == 'acr') {
  name: scopeName
}

var resolvedScopeId = scopeKind == 'foundry'
  ? foundry.id
  : (scopeKind == 'search'
      ? search.id
      : (scopeKind == 'storage'
          ? storage.id
          : acr.id))

resource assignmentFoundry 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (scopeKind == 'foundry') {
  scope: foundry
  name: guid(foundry.id, principalId, roleDefinitionId)
  properties: {
    principalId: principalId
    principalType: principalType
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleDefinitionId)
  }
}

resource assignmentSearch 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (scopeKind == 'search') {
  scope: search
  name: guid(search.id, principalId, roleDefinitionId)
  properties: {
    principalId: principalId
    principalType: principalType
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleDefinitionId)
  }
}

resource assignmentStorage 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (scopeKind == 'storage') {
  scope: storage
  name: guid(storage.id, principalId, roleDefinitionId)
  properties: {
    principalId: principalId
    principalType: principalType
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleDefinitionId)
  }
}

resource assignmentAcr 'Microsoft.Authorization/roleAssignments@2022-04-01' = if (scopeKind == 'acr') {
  scope: acr
  name: guid(acr.id, principalId, roleDefinitionId)
  properties: {
    principalId: principalId
    principalType: principalType
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roleDefinitionId)
  }
}

output scopeResourceId string = resolvedScopeId
