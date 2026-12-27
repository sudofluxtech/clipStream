// The running applications. The pipeline deploys this on every release; imageTag selects the version.
targetScope = 'resourceGroup'

param location string = resourceGroup().location

@description('Image version: the Git commit SHA.')
param imageTag string

@secure()
@minLength(32)
param jwtSecret string

param enableAi bool = true

@description('Set to false only while load testing.')
param rateLimitEnabled bool = true

param maxWorkers int = 3

var suffix = take(uniqueString(resourceGroup().id), 8)
var registryServer = '${registry.name}.azurecr.io'

resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' existing = {
  name: 'acrclipstream${suffix}'
}
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' existing = {
  name: 'stclipstream${suffix}'
}
resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-05-15' existing = {
  name: 'cosmos-clipstream-${suffix}'
}
resource plan 'Microsoft.Web/serverfarms@2023-12-01' existing = {
  name: 'plan-clipstream'
}
resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' existing = {
  name: 'log-clipstream'
}
resource insights 'Microsoft.Insights/components@2020-02-02' existing = {
  name: 'appi-clipstream'
}
resource apiIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: 'id-clipstream-api'
}
resource webIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: 'id-clipstream-web'
}
resource workerIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' existing = {
  name: 'id-clipstream-worker'
}
resource language 'Microsoft.CognitiveServices/accounts@2023-05-01' existing = if (enableAi) {
  name: 'lang-clipstream-${suffix}'
}
resource vision 'Microsoft.CognitiveServices/accounts@2023-05-01' existing = if (enableAi) {
  name: 'vision-clipstream-${suffix}'
}

var sharedSettings = [
  { name: 'COSMOS_ENDPOINT', value: cosmos.properties.documentEndpoint }
  { name: 'COSMOS_DATABASE', value: 'clipstream' }
  { name: 'AZURE_STORAGE_ACCOUNT_NAME', value: storage.name }
  { name: 'APPLICATIONINSIGHTS_CONNECTION_STRING', value: insights.properties.ConnectionString }
]

// ---- API: Azure Web App for Containers ----
resource api 'Microsoft.Web/sites@2023-12-01' = {
  name: 'app-clipstream-${suffix}'
  location: location
  kind: 'app,linux,container'
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${apiIdentity.id}': {} }
  }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    clientAffinityEnabled: false // stateless API: no sticky sessions, so load spreads evenly
    siteConfig: {
      linuxFxVersion: 'DOCKER|${registryServer}/clipstream-api:${imageTag}'
      acrUseManagedIdentityCreds: true
      acrUserManagedIdentityID: apiIdentity.properties.clientId
      alwaysOn: true
      healthCheckPath: '/api/health/' // unhealthy instances are taken out of the load balancer
      ftpsState: 'Disabled'
      minTlsVersion: '1.2'
      http20Enabled: true
      appSettings: concat(sharedSettings, [
        { name: 'AZURE_CLIENT_ID', value: apiIdentity.properties.clientId }
        { name: 'WEBSITES_PORT', value: '8000' }
        { name: 'WEBSITES_ENABLE_APP_SERVICE_STORAGE', value: 'false' }
        { name: 'WEB_CONCURRENCY', value: '2' }
        { name: 'JWT_SECRET', value: jwtSecret }
        { name: 'CORS_ALLOWED_ORIGINS', value: 'https://web-clipstream-${suffix}.azurewebsites.net' }
        { name: 'TRUSTED_PROXIES', value: '1' }
        { name: 'RATE_LIMIT_ENABLED', value: string(rateLimitEnabled) }
        { name: 'APP_VERSION', value: imageTag }
        { name: 'OTEL_SERVICE_NAME', value: 'clipstream-api' }
      ])
    }
  }
}

// ---- Website: the built React files served by Nginx, in a second Web App on the same plan ----
// Static Web Apps would suit this better, but student subscriptions may not allow any of its regions.
resource web 'Microsoft.Web/sites@2023-12-01' = {
  name: 'web-clipstream-${suffix}'
  location: location
  kind: 'app,linux,container'
  identity: {
    type: 'UserAssigned'
    userAssignedIdentities: { '${webIdentity.id}': {} }
  }
  properties: {
    serverFarmId: plan.id
    httpsOnly: true
    clientAffinityEnabled: false
    siteConfig: {
      linuxFxVersion: 'DOCKER|${registryServer}/clipstream-web:${imageTag}'
      acrUseManagedIdentityCreds: true
      acrUserManagedIdentityID: webIdentity.properties.clientId
      alwaysOn: true
      healthCheckPath: '/healthz'
      ftpsState: 'Disabled'
      minTlsVersion: '1.2'
      http20Enabled: true
      appSettings: [
        { name: 'WEBSITES_PORT', value: '80' }
        { name: 'WEBSITES_ENABLE_APP_SERVICE_STORAGE', value: 'false' }
        // The browser calls the API's own address, so the proxy inside this image is not used here.
        { name: 'BACKEND_UPSTREAM', value: '127.0.0.1:9' }
      ]
    }
  }
}

// ---- Worker: Azure Container Apps, scaled by queue length ----
resource environment 'Microsoft.App/managedEnvironments@2026-07-01' = {
  name: 'cae-clipstream'
  location: location
  properties: {
    // Without this, Azure creates an Express environment, which does not support scheduled jobs.
    environmentMode: 'WorkloadProfiles'
    workloadProfiles: [{ name: 'Consumption', workloadProfileType: 'Consumption' }]
    appLogsConfiguration: {
      destination: 'log-analytics'
      logAnalyticsConfiguration: {
        customerId: logs.properties.customerId
        sharedKey: logs.listKeys().primarySharedKey
      }
    }
  }
}

var workerIdentityBlock = {
  type: 'UserAssigned'
  userAssignedIdentities: { '${workerIdentity.id}': {} }
}
var workerRegistries = [{ server: registryServer, identity: workerIdentity.id }]
var workerImage = '${registryServer}/clipstream-worker:${imageTag}'
var workerSettings = concat(sharedSettings, [
  { name: 'AZURE_CLIENT_ID', value: workerIdentity.properties.clientId }
  { name: 'APP_VERSION', value: imageTag }
  { name: 'OTEL_SERVICE_NAME', value: 'clipstream-worker' }
])

resource worker 'Microsoft.App/containerApps@2025-01-01' = {
  name: 'clipstream-worker'
  location: location
  identity: workerIdentityBlock
  properties: {
    environmentId: environment.id
    configuration: {
      activeRevisionsMode: 'Single'
      registries: workerRegistries
      secrets: enableAi
        ? [
            { name: 'language-key', value: language!.listKeys().key1 }
            { name: 'vision-key', value: vision!.listKeys().key1 }
          ]
        : []
    }
    template: {
      terminationGracePeriodSeconds: 120 // let the current job finish when scaling in
      containers: [
        {
          name: 'worker'
          image: workerImage
          resources: { cpu: json('0.5'), memory: '1Gi' }
          env: concat(
            workerSettings,
            enableAi
              ? [
                  { name: 'AZURE_LANGUAGE_ENDPOINT', value: language!.properties.endpoint }
                  { name: 'AZURE_LANGUAGE_KEY', secretRef: 'language-key' }
                  { name: 'AZURE_VISION_ENDPOINT', value: vision!.properties.endpoint }
                  { name: 'AZURE_VISION_KEY', secretRef: 'vision-key' }
                ]
              : []
          )
        }
      ]
      scale: {
        minReplicas: 0 // no jobs, no cost
        maxReplicas: maxWorkers
        rules: [
          {
            name: 'queue-length'
            azureQueue: {
              accountName: storage.name
              queueName: 'media-jobs'
              queueLength: 3 // aim for one worker per 3 waiting jobs
              identity: workerIdentity.id
            }
          }
        ]
      }
    }
  }
}

// ---- Hourly repair job (see backend/app/reconcile.py) ----
resource reconcile 'Microsoft.App/jobs@2025-01-01' = {
  name: 'clipstream-reconcile'
  location: location
  identity: workerIdentityBlock
  properties: {
    environmentId: environment.id
    configuration: {
      triggerType: 'Schedule'
      scheduleTriggerConfig: { cronExpression: '15 * * * *' }
      replicaTimeout: 300
      replicaRetryLimit: 1
      registries: workerRegistries
    }
    template: {
      containers: [
        {
          name: 'reconcile'
          image: workerImage
          command: ['python', '-m', 'app.reconcile']
          resources: { cpu: json('0.25'), memory: '0.5Gi' }
          env: workerSettings
        }
      ]
    }
  }
}

output apiUrl string = 'https://${api.properties.defaultHostName}'
output websiteUrl string = 'https://${web.properties.defaultHostName}'
