// storage.bicep — Storage account + the `knowledge` blob container.
// scripts/postprovision.ps1 uploads the policy markdown files into
// `knowledge/` and the AI Search indexer reads them from there.

param location string
param tags object
param storageAccountName string

resource sa 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: storageAccountName
  location: location
  tags: tags
  sku: { name: 'Standard_LRS' }
  kind: 'StorageV2'
  properties: {
    minimumTlsVersion: 'TLS1_2'
    allowBlobPublicAccess: false
    allowSharedKeyAccess: true
    networkAcls: { defaultAction: 'Allow', bypass: 'AzureServices' }
  }
}

resource blobs 'Microsoft.Storage/storageAccounts/blobServices@2023-05-01' = {
  parent: sa
  name: 'default'
}

resource knowledge 'Microsoft.Storage/storageAccounts/blobServices/containers@2023-05-01' = {
  parent: blobs
  name: 'knowledge'
  properties: { publicAccess: 'None' }
}

output name string = sa.name
output id string = sa.id
output knowledgeContainerName string = knowledge.name
output blobEndpoint string = sa.properties.primaryEndpoints.blob
