# ClipStream – Azure deployment guide

You run the commands below once, in **Azure Cloud Shell**. After that, every change merged to `main` is
tested and deployed by GitHub Actions.

| Where | What happens there |
|---|---|
| Azure Cloud Shell (`>_` in portal.azure.com, choose **Bash**) | One-time set-up, scaling experiments |
| GitHub | Code, tests, image builds, deployments |
| University VM (Docker) | Local demonstration of the whole system, load generator |

```
Browser ──► Static Web Apps (React)
   ├─ HTTPS + JWT ─► Azure Web App: FastAPI container ─► Cosmos DB for NoSQL
   │                        │ sends job
   │                        ▼
   │                 Queue Storage ─► Container Apps worker (0–3) ─► thumbnails, Azure AI
   └─ signed URL ──► Blob Storage (videos go directly, never through the API)
```

## 1. Check the subscription

```bash
az account show -o table                          # your student subscription should be listed
az policy assignment list --query "[].{name:name, title:displayName}" -o table
```
If there is a policy such as *Allowed locations*, list its regions and pick one of them:
```bash
az policy assignment show --name <name> --query parameters -o json
```
```bash
export LOCATION=uksouth        # or a region from that list
export RG=rg-clipstream
for p in Microsoft.App Microsoft.Web Microsoft.DocumentDB Microsoft.Storage Microsoft.ContainerRegistry \
         Microsoft.OperationalInsights Microsoft.Insights Microsoft.CognitiveServices Microsoft.ManagedIdentity; do
  az provider register --namespace $p; done
az provider list --query "[?registrationState=='Registering'].namespace" -o tsv   # repeat until empty
# Is the Cosmos DB free tier still available? "true" in the list means it is already used.
az cosmosdb list --query "[].{name:name, freeTier:enableFreeTier}" -o table
```
📸 **Evidence:** the subscription name and the allowed regions.

## 2. Create the infrastructure

**This step starts costs:** the Web App plan (B1) and the container registry are billed per hour or day.
Set a budget alert first: *Cost Management → Budgets → Add*.

```bash
git clone https://github.com/sudofluxtech/clipStream.git && cd clipStream
az group create -n $RG -l $LOCATION

# Preview: read the list of resources before creating anything
az deployment group what-if -g $RG -f infra/foundation.bicep -p planSku=P0v3

az deployment group create -g $RG -n foundation -f infra/foundation.bicep -p planSku=P0v3
az appservice plan update -g $RG -n plan-clipstream --sku B1      # straight back to the cheap size
```
Why P0v3 first? Some Azure hardware cannot run P0v3 later. Starting there guarantees that the autoscaling
experiment in section 6 will work.

| Error mentions | Add to both commands |
|---|---|
| Free tier already used | `-p cosmosFreeTier=false` (then 1000 RU/s is billed, so check the price first) |
| `CognitiveServices`, or Responsible AI terms | `-p enableAi=false` (the app works without AI) |
| Location not allowed for `staticSites` | `-p websiteLocation=<another allowed value>` |
| `P0v3` not available, or quota | use `planSku=B1` and skip autoscaling, or choose another region |

📸 **Evidence:** the what-if output and the resource group overview.

## 3. Connect GitHub

```bash
az deployment group show -g $RG -n foundation --query "properties.outputs.*.value" -o tsv
az deployment group show -g $RG -n foundation --query properties.outputs -o json   # the same, with names
```
On GitHub: **Settings → Secrets and variables → Actions**.

| Tab | Name | Value |
|---|---|---|
| Variables | `AZURE_CLIENT_ID`, `AZURE_TENANT_ID`, `AZURE_SUBSCRIPTION_ID`, `ACR_NAME`, `RESOURCE_GROUP`, `API_BASE_URL` | from the output above |
| Variables | `ENABLE_AI` | `false` only if you used `enableAi=false` |
| Variables | `AZURE_DEPLOY` | `true` – this switches deployment on |
| Secrets | `JWT_SECRET` | output of `openssl rand -hex 32` |
| Secrets | `SWA_DEPLOYMENT_TOKEN` | output of the command below |

```bash
az staticwebapp secrets list -g $RG -n <WEBSITE_NAME> --query properties.apiKey -o tsv
```
Never paste the two secrets into a chat, a slide or a screenshot.

## 4. Deploy

Merge to `main`, or open **Actions → CI/CD → Run workflow** on `main`. The jobs test the code, build two
images tagged with the commit SHA, deploy `infra/apps.bicep`, wait until the new version answers, and publish
the website.

✅ **Check:** open `WEBSITE_URL`, register, upload a short MP4 and watch *Processing…* change to the published
video. Or run the automatic check (Python 3, any machine):
```bash
python3 scripts/smoke_test.py https://<app>.azurewebsites.net --video clip.mp4
```
**Let yourself see the data.** Account keys are switched off, so even the subscription owner needs a read role to
open blobs, queue messages and database items in the portal:
```bash
ME=$(az ad signed-in-user show --query id -o tsv)
STORAGE_ID=$(az storage account list -g $RG --query "[0].id" -o tsv)
COSMOS=$(az cosmosdb list -g $RG --query "[0].name" -o tsv)
for role in "Storage Blob Data Reader" "Storage Queue Data Reader"; do
  az role assignment create --assignee-object-id $ME --assignee-principal-type User --role "$role" --scope $STORAGE_ID
done
az cosmosdb sql role assignment create -g $RG -a $COSMOS --scope "/" --principal-id $ME \
  --role-definition-id 00000000-0000-0000-0000-000000000001      # built-in Data Reader
```
Wait a few minutes, then choose **Microsoft Entra** sign-in if the portal offers a choice of access method.

📸 **Evidence:** the green pipeline; registry tags; Web App overview; in Cosmos DB *Data Explorer* a video
item with its like and comment under the same `videoId`; the blob; the worker's log.

**Roll back:** *Actions* → the last good run → **Re-run all jobs**. It redeploys that commit's version.

## 5. Whole system on the university VM

```bash
git clone https://github.com/sudofluxtech/clipStream.git && cd clipStream
docker compose up -d --build --scale api=3 --scale worker=2
docker compose ps
for i in 1 2 3 4 5 6; do curl -s http://localhost:8080/api/health/; echo; done     # different "instance" values
```
Open `http://localhost:8080`. Failure demonstrations:

| Demonstration | Commands | Expected |
|---|---|---|
| Queue holds work while the worker is down | `docker compose stop worker`, upload a video, `docker compose start worker` | Stays *Processing*, then publishes |
| Replica failure | `docker kill <one api container>` | The others keep answering (brief errors possible for ~10 s) |

Lab VMs may be wiped after a session: push code to GitHub and copy your screenshots off it.

## 6. Scaling experiments

```bash
WEBAPP=$(az webapp list -g $RG --query "[0].name" -o tsv)
az webapp config appsettings set -g $RG -n $WEBAPP --settings RATE_LIMIT_ENABLED=false -o none
```
Upload at least 12 videos, so that the feed has a second page. Then, on the VM:
```bash
mkdir -p loadtests/results
docker run --rm -v "$PWD/loadtests:/mnt/locust" locustio/locust -f /mnt/locust/locustfile.py \
  --host https://$WEBAPP.azurewebsites.net --headless -u 25 -r 5 -t 5m --csv /mnt/locust/results/A-1x-25u
```
Repeat with `-u 1`, `10`, `25` and `50`, three times each if you can. Stop if errors stay above 2 %.

| Experiment | Set-up (Cloud Shell) |
|---|---|
| A – one instance | `az appservice plan update -g $RG -n plan-clipstream --sku P0V3 --number-of-workers 1` |
| B – two instances | same command with `--number-of-workers 2` |
| C – autoscale 1–3 | commands below |
| Vertical scaling | one instance, `--sku B1` compared with `--sku P0V3` |
| Database | compare the RU columns of *feed* (cross-partition query) and *video detail* (point read) in `*_cosmos.csv` |
| Worker | upload several videos at once and watch the worker's replica count |

```bash
PLAN=$(az appservice plan show -g $RG -n plan-clipstream --query id -o tsv)
az monitor autoscale create -g $RG --resource $PLAN -n autoscale-clipstream --min-count 1 --max-count 3 --count 1
az monitor autoscale rule create -g $RG --autoscale-name autoscale-clipstream --scale out 1 \
  --condition "CpuPercentage > 60 avg 3m" --cooldown 3
az monitor autoscale rule create -g $RG --autoscale-name autoscale-clipstream --scale in 1 \
  --condition "CpuPercentage < 30 avg 5m" --cooldown 5
```
**Keep the plan size the same in A, B and C**, or the comparison is not fair. Scaling takes several minutes, so
use a run of 15 minutes or more for C.

**When finished, return to the cheap, protected setting:**
```bash
az monitor autoscale delete -g $RG -n autoscale-clipstream
az appservice plan update -g $RG -n plan-clipstream --sku B1 --number-of-workers 1
az webapp config appsettings set -g $RG -n $WEBAPP --settings RATE_LIMIT_ENABLED=true -o none
```
📸 **Evidence:** Locust CSV files, plan *Metrics* (CPU, instance count), autoscale *Run history*, Application
Insights *Performance*, Cosmos DB *Metrics* (RU, 429s).

Useful Application Insights query (**Logs**) – requests, latency and RU per operation:
```kusto
traces
| where message == "request"
| extend path = replace_regex(tostring(customDimensions.path), @"[0-9a-f]{32}(-[0-9a-f]{32})?", "{id}")
| extend ms = todouble(customDimensions.duration_ms), ru = todouble(customDimensions.ru)
| summarize requests = count(), p50 = percentile(ms, 50), p95 = percentile(ms, 95), averageRU = avg(ru) by path
```

## 7. Cost control

| Resource | Billing |
|---|---|
| Web App plan | per hour, even when idle or stopped; B1 is the cheap setting |
| Container registry | per day |
| Cosmos DB | free within 1000 RU/s and 25 GB on a free-tier account |
| Worker | only while jobs are processed (scales to zero) |

After your marks are released: `az group delete -n $RG` deletes everything, permanently.

## Troubleshooting

| Symptom | Likely cause and fix |
|---|---|
| `azure/login` fails, *no matching federated identity* | The error prints the subject GitHub sent. Redeploy the foundation with `-p githubRepository=<owner/name exactly as shown>` |
| Web App shows *Application Error* | Portal → Web App → **Log stream**. A role granted minutes ago may not be active yet: wait 10 minutes and restart |
| `/api/health/ready/` returns 503 | The API cannot reach Cosmos DB; check its role assignment and `COSMOS_ENDPOINT` |
| Upload fails with a CORS message | The site address differs from the one in Blob Storage → *Resource sharing (CORS)* |
| Video stays *Processing* | Portal → `clipstream-worker` → **Log stream**; look in the `media-jobs-poison` queue |
| Sentiment is never shown | AI is off or its free quota is used up; everything else keeps working |
