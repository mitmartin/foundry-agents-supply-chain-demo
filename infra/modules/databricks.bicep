// databricks.bicep — Optional Databricks workspace.
// This is gated behind `provisionDatabricks=true` because most demos
// reuse an existing workspace (BYO). When enabled, this just creates the
// workspace skeleton. You still need to:
//   1. Open the workspace, create a serverless SQL warehouse.
//   2. Generate a PAT and run scripts/postprovision to seed tables.

param location string
param tags object
param workspaceName string
param managedResourceGroupName string

resource workspace 'Microsoft.Databricks/workspaces@2024-05-01' = {
  name: workspaceName
  location: location
  tags: tags
  sku: { name: 'premium' }
  properties: {
    managedResourceGroupId: subscriptionResourceId('Microsoft.Resources/resourceGroups', managedResourceGroupName)
    publicNetworkAccess: 'Enabled'
  }
}

output workspaceName string = workspace.name
output workspaceId string = workspace.id
output workspaceUrl string = 'https://${workspace.properties.workspaceUrl}'
