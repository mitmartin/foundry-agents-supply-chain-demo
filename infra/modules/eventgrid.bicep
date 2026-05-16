// eventgrid.bicep — Event Grid topic for IoT low-stock events.
// The reorder workflow listens for events on this topic; tools/iot
// can also POST events here from a real device fleet.

param location string
param tags object
param topicName string

resource topic 'Microsoft.EventGrid/topics@2024-06-01-preview' = {
  name: topicName
  location: location
  tags: tags
  properties: {
    inputSchema: 'EventGridSchema'
    publicNetworkAccess: 'Enabled'
  }
}

output name string = topic.name
output id string = topic.id
output endpoint string = topic.properties.endpoint
