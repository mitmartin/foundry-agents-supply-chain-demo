// containerapp.bicep — ACR + Container Apps environment + backend + frontend.
//
// Two services, both fronted by Container Apps:
//   - backend  : FastAPI image (Dockerfile) on port 8000
//   - frontend : nginx-served React build (Dockerfile.frontend) on port 80
//
// The frontend nginx config uses envsubst (`${BACKEND_URL}` and
// `${BACKEND_HOST}`), so we wire those env vars from the backend FQDN.
//
// Both apps use system-assigned managed identities; RBAC roles are
// granted in _resources.bicep (rbacBackend* / rbacFrontend*).

param location string
param tags object
param containerRegistryName string
param containerAppsEnvName string
param backendAppName string
param frontendAppName string

param logAnalyticsCustomerId string
@secure()
param logAnalyticsSharedKey string

@secure()
param appInsightsConnectionString string

param foundryEndpoint string
param foundryAccountName string
param foundryProjectName string
param chatModelName string
param reasoningModelName string

param searchEndpoint string
param searchServiceName string
param storageAccountName string
param knowledgeContainerName string
param eventGridTopicEndpoint string
param eventGridTopicName string

// Optional Databricks wiring. These are empty on first provision (no
// warehouse exists yet) and get backfilled into the azd environment by
// scripts/postprovision.ps1 → scripts/bootstrap_databricks.py. On any
// subsequent `azd up` they flow through here so the container app is
// in sync without needing the runtime env-var patch.
param databricksHost string = ''
param databricksWarehouseId string = ''
param databricksCatalog string = 'contoso_logistics'
param databricksSchema string = 'operational'

// Optional Fabric Data Agent wiring. Customer fills these in via
// `azd env set FABRIC_WORKSPACE_ID …` after creating the Data Agent
// in the Fabric portal (see FABRIC_DATA_AGENT_SETUP.md).
param fabricWorkspaceId string = ''
param fabricDataAgentId string = ''

// Placeholder image used at first deploy. azd will overwrite both
// container images via `azd deploy`.
var placeholderImage = 'mcr.microsoft.com/azuredocs/containerapps-helloworld:latest'

// ---------------------------------------------------------------------
// Container Registry (so azd has somewhere to push images)
// ---------------------------------------------------------------------

resource acr 'Microsoft.ContainerRegistry/registries@2023-11-01-preview' = {
  name: containerRegistryName
  location: location
  tags: tags
  sku: { name: 'Basic' }
  properties: {
    adminUserEnabled: false
    publicNetworkAccess: 'Enabled'
  }
}

// ---------------------------------------------------------------------
// Container Apps environment
// ---------------------------------------------------------------------

resource cae 'Microsoft.App/managedEnvironments@2024-03-01' = {
  name: containerAppsEnvName
  location: location
  tags: tags
  properties: {
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logAnalyticsCustomerId
        sharedKey: logAnalyticsSharedKey
      }
    }
  }
}

// ---------------------------------------------------------------------
// Backend container app (FastAPI)
// ---------------------------------------------------------------------

resource backend 'Microsoft.App/containerApps@2024-03-01' = {
  name: backendAppName
  location: location
  // The 'azd-service-name' tag tells azd which Bicep-managed app
  // corresponds to which `services:` entry in azure.yaml.
  tags: union(tags, { 'azd-service-name': 'backend' })
  identity: { type: 'SystemAssigned' }
  properties: {
    environmentId: cae.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        // Port 80 matches the bootstrap placeholder image so the initial
        // revision provisions instantly. The real FastAPI image listens
        // on the same port via the BACKEND_PORT env var below.
        targetPort: 80
        transport: 'auto'
        allowInsecure: false
        corsPolicy: {
          allowedOrigins: ['*']
          allowedMethods: ['GET', 'POST', 'PUT', 'DELETE', 'OPTIONS']
          allowedHeaders: ['*']
          exposeHeaders: ['*']
          allowCredentials: false
        }
      }
      // No `registries` block at provision time — the placeholder image
      // is public (mcr.microsoft.com) so it doesn't need ACR creds, and
      // adding the ACR with `identity: 'system'` here would cause the
      // platform to validate the MI's ACR-pull role before RBAC has
      // propagated, leading to a 20-minute "Operation expired" hang.
      // `azd deploy` configures the ACR registry on the container app
      // automatically when it pushes the real image.
      secrets: [
        { name: 'appinsights-conn', value: appInsightsConnectionString }
      ]
    }
    template: {
      containers: [
        {
          name: 'backend'
          image: placeholderImage
          resources: {
            cpu: json('1.0')
            memory: '2Gi'
          }
          env: [
            { name: 'AZURE_AI_PROJECT_ENDPOINT', value: foundryEndpoint }
            { name: 'AZURE_AI_MODEL_DEPLOYMENT_NAME', value: chatModelName }
            { name: 'AZURE_AI_REASONING_MODEL_DEPLOYMENT_NAME', value: reasoningModelName }
            { name: 'AZURE_FOUNDRY_ACCOUNT_NAME', value: foundryAccountName }
            { name: 'AZURE_FOUNDRY_PROJECT_NAME', value: foundryProjectName }
            // The backend uses these to build deep-links into the Foundry portal
            // (`ai.azure.com/nextgen/r/...`) so the React UI can show "Open in
            // Foundry" buttons on every agent page.
            { name: 'AZURE_SUBSCRIPTION_ID', value: subscription().subscriptionId }
            { name: 'AZURE_RESOURCE_GROUP', value: resourceGroup().name }
            { name: 'AZURE_SEARCH_ENDPOINT', value: searchEndpoint }
            { name: 'AZURE_SEARCH_SERVICE_NAME', value: searchServiceName }
            { name: 'POLICY_SEARCH_INDEX_NAME', value: 'contoso-policies' }
            { name: 'AZURE_STORAGE_ACCOUNT_NAME', value: storageAccountName }
            { name: 'AZURE_KNOWLEDGE_CONTAINER_NAME', value: knowledgeContainerName }
            { name: 'EVENT_GRID_TOPIC_NAME', value: eventGridTopicName }
            { name: 'EVENT_GRID_TOPIC_ENDPOINT', value: eventGridTopicEndpoint }
            { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', secretRef: 'appinsights-conn' }
            { name: 'AZURE_EXPERIMENTAL_ENABLE_GENAI_TRACING', value: 'true' }
            { name: 'BACKEND_HOST', value: '0.0.0.0' }
            { name: 'BACKEND_PORT', value: '80' }
            { name: 'DATABRICKS_HOST', value: databricksHost }
            { name: 'DATABRICKS_WAREHOUSE_ID', value: databricksWarehouseId }
            { name: 'DATABRICKS_CATALOG', value: databricksCatalog }
            { name: 'DATABRICKS_SCHEMA', value: databricksSchema }
            { name: 'FABRIC_WORKSPACE_ID', value: fabricWorkspaceId }
            { name: 'FABRIC_DATA_AGENT_ID', value: fabricDataAgentId }
            // Used to build deep-links the hosted agent can hand back to
            // the user (e.g. the Approvals page URL surfaced when a
            // dispatched reorder plan triggers the HITL gate).
            { name: 'FRONTEND_URL', value: 'https://${frontendAppName}.${cae.properties.defaultDomain}' }
          ]
          // No probes during initial provisioning — the placeholder image
          // doesn't listen on port 8000, which would cause ARM to time out
          // waiting for the revision to become healthy. `azd deploy` will
          // push the real image; readiness is verified by the FastAPI
          // `/healthz` endpoint at runtime.
        }
      ]
      scale: {
        // Real revision pushed by `azd deploy` replaces this one. Default
        // minReplicas=1 so that user traffic doesn't pay a cold start.
        minReplicas: 1
        maxReplicas: 3
      }
    }
  }
}

// ---------------------------------------------------------------------
// Frontend container app (nginx + React build)
// ---------------------------------------------------------------------

var backendFqdn = backend.properties.configuration.ingress.fqdn

resource frontend 'Microsoft.App/containerApps@2024-03-01' = {
  name: frontendAppName
  location: location
  tags: union(tags, { 'azd-service-name': 'frontend' })
  identity: { type: 'SystemAssigned' }
  properties: {
    environmentId: cae.id
    configuration: {
      activeRevisionsMode: 'Single'
      ingress: {
        external: true
        targetPort: 80
        transport: 'auto'
        allowInsecure: false
      }
      // (See backend block above for why no `registries` block here.)
    }
    template: {
      containers: [
        {
          name: 'frontend'
          image: placeholderImage
          resources: {
            cpu: json('0.5')
            memory: '1Gi'
          }
          env: [
            // Consumed by nginx envsubst at container start (see frontend/nginx.conf)
            { name: 'BACKEND_URL', value: 'https://${backendFqdn}' }
            { name: 'BACKEND_HOST', value: backendFqdn }
          ]
        }
      ]
      scale: {
        // Real revision pushed by `azd deploy` replaces this one.
        minReplicas: 1
        maxReplicas: 2
      }
    }
  }
}

output containerRegistryName string = acr.name
output containerRegistryLoginServer string = acr.properties.loginServer
output containerAppsEnvName string = cae.name

output backendAppName string = backend.name
output backendUrl string = 'https://${backend.properties.configuration.ingress.fqdn}'
output backendPrincipalId string = backend.identity.principalId

output frontendAppName string = frontend.name
output frontendUrl string = 'https://${frontend.properties.configuration.ingress.fqdn}'
output frontendPrincipalId string = frontend.identity.principalId
