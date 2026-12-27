// Long-lived resources, identities and permissions. YOU deploy this once, because it grants roles:
//   az deployment group create -g rg-clipstream -f infra/foundation.bicep
// The pipeline then deploys infra/apps.bicep and needs no right to change permissions.
targetScope = 'resourceGroup'

@description('Region for all resources. Student subscriptions allow only a few.')
param location string = resourceGroup().location

@description('GitHub repository allowed to deploy, as owner@ownerId/name@repositoryId (case-sensitive).')
param githubRepository string = 'sudofluxtech@251662730/clipStream@1489155056'

@description('Only one Cosmos DB account per subscription can use the free tier.')
param cosmosFreeTier bool = true

@description('Create the free (F0) Azure AI resources. Set to false if your subscription blocks them.')
param enableAi bool = true

@description('B1 for development. P0v3 for autoscaling tests.')
param planSku string = 'B1'

var suffix = take(uniqueString(resourceGroup().id), 8)
var websiteUrl = 'https://web-clipstream-${suffix}.azurewebsites.net'
var roles = {
  acrPull: '7f951dda-4ed3-4680-a7ca-43fe172d538d'
  blobContributor: 'ba92f5b4-2d11-453d-a403-e96b0029c9fe'
  queueContributor: '974c5e8b-45b9-4653-ba55-5f855dd0fb88'
  queueSender: 'c6a89b2d-59bc-44d0-9896-0f6e12d7b80a'
  contributor: 'b24988ac-6180-42a0-ab88-20f7382dd24c'
}

// ---- Identities: no passwords or keys are needed between our own services ----
resource apiIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-clipstream-api'
  location: location
}

resource workerIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-clipstream-worker'
  location: location
}

resource webIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-clipstream-web'
  location: location
}

resource githubIdentity 'Microsoft.ManagedIdentity/userAssignedIdentities@2023-01-31' = {
  name: 'id-clipstream-github'
  location: location

  // Trusts only workflow jobs of this repository that run in its "production" environment.
  resource production 'federatedIdentityCredentials' = {
    name: 'github-production'
    properties: {
      issuer: 'https://token.actions.githubusercontent.com'
      subject: 'repo:${githubRepository}:environment:production'
      audiences: ['api://AzureADTokenExchange']
    }
  }
}

// ---- Container registry ----
resource registry 'Microsoft.ContainerRegistry/registries@2023-07-01' = {
  name: 'acrclipstream${suffix}'
  location: location
  sku: { name: 'Basic' }
  properties: { adminUserEnabled: false }
}

// ---- Storage: private videos and thumbnails, plus the job queues ----
resource storage 'Microsoft.Storage/storageAccounts@2023-05-01' = {
  name: 'stclipstream${suffix}'
  location: location
  kind: 'StorageV2'
  sku: { name: 'Standard_LRS' }
  properties: {
    minimumTlsVersion: 'TLS1_2'
    supportsHttpsTrafficOnly: true
    allowBlobPublicAccess: false
    allowSharedKeyAccess: false
  }

  resource blobs 'blobServices' = {
    name: 'default'
    properties: {
      cors: {
        corsRules: [
          {
            allowedOrigins: [websiteUrl]
            allowedMethods: ['GET', 'HEAD', 'PUT', 'OPTIONS']
            allowedHeaders: ['*']
            exposedHeaders: ['*']
            maxAgeInSeconds: 3600
          }
        ]
      }
    }

    resource media 'containers' = {
      name: 'media'
      properties: { publicAccess: 'None' }
    }
  }

  resource queues 'queueServices' = {
    name: 'default'

    resource jobs 'queues' = { name: 'media-jobs' }
    resource poison 'queues' = { name: 'media-jobs-poison' }
  }
}

// ---- Cosmos DB for NoSQL ----
resource cosmos 'Microsoft.DocumentDB/databaseAccounts@2024-05-15' = {
  name: 'cosmos-clipstream-${suffix}'
  location: location
  kind: 'GlobalDocumentDB'
  properties: {
    databaseAccountOfferType: 'Standard'
    enableFreeTier: cosmosFreeTier
    disableLocalAuth: true // no account keys: access only through Entra ID roles
    consistencyPolicy: { defaultConsistencyLevel: 'Session' }
    locations: [{ locationName: location, failoverPriority: 0, isZoneRedundant: false }]
    minimalTlsVersion: 'Tls12'
  }

  resource database 'sqlDatabases' = {
    name: 'clipstream'
    properties: {
      resource: { id: 'clipstream' }
      options: { throughput: 1000 } // shared by both containers; equals the free-tier allowance
    }

    resource users 'containers' = {
      name: 'users'
      properties: {
        resource: {
          id: 'users'
          partitionKey: { paths: ['/id'], kind: 'Hash', version: 2 }
          // Only ever read by ID, so indexing would cost RUs on every write for no benefit.
          indexingPolicy: { indexingMode: 'none', automatic: false }
        }
      }
    }

    resource videos 'containers' = {
      name: 'videos'
      properties: {
        resource: {
          id: 'videos'
          partitionKey: { paths: ['/videoId'], kind: 'Hash', version: 2 }
          // Index only what queries filter or sort on. Long text is excluded to make writes cheaper.
          indexingPolicy: {
            indexingMode: 'consistent'
            automatic: true
            includedPaths: [
              { path: '/type/?' }
              { path: '/visible/?' }
              { path: '/sort_key/?' }
              { path: '/author_id/?' }
              { path: '/author_key/?' }
              { path: '/status/?' }
              { path: '/sentiment/?' }
              { path: '/created_at/?' }
            ]
            excludedPaths: [{ path: '/*' }]
          }
        }
      }
    }
  }
}

// ---- Permissions: each identity gets only what it uses ----
resource pullImages 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for identity in ['api', 'worker']: {
    name: guid(registry.id, identity, roles.acrPull)
    scope: registry
    properties: {
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull)
      principalId: identity == 'api' ? apiIdentity.properties.principalId : workerIdentity.properties.principalId
      principalType: 'ServicePrincipal'
    }
  }
]

resource webPullsImages 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(registry.id, 'web', roles.acrPull)
  scope: registry
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.acrPull)
    principalId: webIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource useBlobs 'Microsoft.Authorization/roleAssignments@2022-04-01' = [
  for identity in ['api', 'worker']: {
    name: guid(storage.id, identity, roles.blobContributor)
    scope: storage
    properties: {
      roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.blobContributor)
      principalId: identity == 'api' ? apiIdentity.properties.principalId : workerIdentity.properties.principalId
      principalType: 'ServicePrincipal'
    }
  }
]

resource apiSendsJobs 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, 'api', roles.queueSender)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.queueSender)
    principalId: apiIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource workerHandlesJobs 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(storage.id, 'worker', roles.queueContributor)
  scope: storage
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.queueContributor)
    principalId: workerIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

resource githubDeploys 'Microsoft.Authorization/roleAssignments@2022-04-01' = {
  name: guid(resourceGroup().id, 'github', roles.contributor)
  properties: {
    roleDefinitionId: subscriptionResourceId('Microsoft.Authorization/roleDefinitions', roles.contributor)
    principalId: githubIdentity.properties.principalId
    principalType: 'ServicePrincipal'
  }
}

// Cosmos DB has its own data roles; ...0002 is the built-in "Data Contributor".
resource useDatabase 'Microsoft.DocumentDB/databaseAccounts/sqlRoleAssignments@2024-05-15' = [
  for identity in ['api', 'worker']: {
    parent: cosmos
    name: guid(cosmos.id, identity, 'data-contributor')
    properties: {
      roleDefinitionId: '${cosmos.id}/sqlRoleDefinitions/00000000-0000-0000-0000-000000000002'
      principalId: identity == 'api' ? apiIdentity.properties.principalId : workerIdentity.properties.principalId
      scope: cosmos.id
    }
  }
]

// ---- Monitoring ----
resource logs 'Microsoft.OperationalInsights/workspaces@2023-09-01' = {
  name: 'log-clipstream'
  location: location
  properties: {
    sku: { name: 'PerGB2018' }
    retentionInDays: 30
    workspaceCapping: { dailyQuotaGb: json('0.15') } // cost guard
  }
}

resource insights 'Microsoft.Insights/components@2020-02-02' = {
  name: 'appi-clipstream'
  location: location
  kind: 'web'
  properties: { Application_Type: 'web', WorkspaceResourceId: logs.id }
}

// ---- Compute shared by the API and the website ----
resource plan 'Microsoft.Web/serverfarms@2023-12-01' = {
  name: 'plan-clipstream'
  location: location
  kind: 'linux'
  sku: { name: planSku, capacity: 1 }
  properties: { reserved: true }
}

// ---- Azure AI (free tier) ----
resource language 'Microsoft.CognitiveServices/accounts@2023-05-01' = if (enableAi) {
  name: 'lang-clipstream-${suffix}'
  location: location
  kind: 'TextAnalytics'
  sku: { name: 'F0' }
  properties: { customSubDomainName: 'lang-clipstream-${suffix}' }
}

resource vision 'Microsoft.CognitiveServices/accounts@2023-05-01' = if (enableAi) {
  name: 'vision-clipstream-${suffix}'
  location: location
  kind: 'ComputerVision'
  sku: { name: 'F0' }
  properties: { customSubDomainName: 'vision-clipstream-${suffix}' }
}

// ---- Values to copy into GitHub (none of them is secret) ----
output AZURE_CLIENT_ID string = githubIdentity.properties.clientId
output AZURE_TENANT_ID string = tenant().tenantId
output AZURE_SUBSCRIPTION_ID string = subscription().subscriptionId
output ACR_NAME string = registry.name
output RESOURCE_GROUP string = resourceGroup().name
output API_BASE_URL string = 'https://app-clipstream-${suffix}.azurewebsites.net/api'
output LOCATION string = location
output WEBSITE_URL string = websiteUrl
