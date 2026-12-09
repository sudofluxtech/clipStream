# ClipStream – Deployment Guide

Nothing is installed on your own PC. Everything runs in one of four places:

| Where | What runs there |
|---|---|
| **GitHub** | Source code, CI/CD pipeline (tests, image builds, deployments) |
| **Cloud VM** (Ubuntu + Docker) | Docker Compose test run, Azure CLI, Kubernetes (k3s), Locust load tests |
| **Azure (PaaS)** | Container Apps (API), Static Web Apps (frontend), PostgreSQL, Blob Storage, AI services, ACR, monitoring |
| **Your browser** | Using the app, Azure Portal, GitHub |

```
Browser ─HTTPS─► Static Web Apps (React)                                   [Free]
   │
   ├─HTTPS/JWT─► Container Apps: Django API  (0..5 replicas, HTTP autoscale)
   │               ├──► PostgreSQL Flexible Server (B1ms)
   │               ├──► Azure AI Language (comment sentiment)            [F0 free]
   │               ├──► Azure AI Vision (thumbnail tags + moderation)    [F0 free]
   │               └──► issues short-lived SAS URLs (Valet Key pattern)
   └─PUT/GET video directly──► Blob Storage (private container "media")
GitHub Actions ─OIDC─► ACR ─► Container Apps        Logs/metrics ─► App Insights + Log Analytics
Cloud VM: k3s Kubernetes cluster (Ingress → Nginx → backend Deployment + HPA) using the same ACR images,
          the same Azure PostgreSQL and the same Blob Storage  → the "advanced deployment topology"
```

Work through the parts in order. Each part ends with a **✅ Check** and the **📸 Evidence** to capture
for your slides/video. Commands are for **bash on the VM** unless stated otherwise.

---

## Part 1 – Put the code on GitHub

1. Sign in to GitHub → **New repository** → name `clipstream` → *Public* (or Private) →
   **do not** add a README/.gitignore → **Create repository**.
2. Upload the code (choose one):
   * **Browser (no tools):** on the empty repo page click **uploading an existing file**, open the
     `clipstream` folder in Windows Explorer, select **everything inside it** (including `.github`,
     `.gitignore`, `.gitattributes`; enable *View → Hidden items* if you can't see them) and drag it in.
     Commit message: `feat: initial ClipStream application`.
   * **Git on the VM:** copy the folder to the VM (e.g. `scp -r clipstream <user>@<vm-ip>:~`) and run
     `git init && git add . && git commit -m "feat: initial ClipStream application"`, then follow GitHub's
     "push an existing repository" commands.
3. The pipeline runs immediately. The two **test jobs should pass**; the deploy jobs are skipped or
   fail until Part 5 is done – that is expected.

✅ **Check:** GitHub → **Actions** → *CI/CD* run shows `Backend - lint and test` and `Frontend - test and build` green.
📸 **Evidence:** screenshot of the green test jobs (and the test log showing the pytest summary).

> If `Check migrations match models` fails, run on the VM:
> `docker compose run --rm backend python manage.py makemigrations` (after Part 3), commit the new
> migration file and push.

---

## Part 2 – Prepare the cloud VM

> **Windows VM with Docker Desktop (the setup actually used):** skip the Linux commands below.
> Run all `az` commands in **Azure Cloud Shell** (Portal → `>_` → Bash) – it already has the Azure
> CLI, bash and openssl. Use the VM only for `git` and `docker` commands (Command Prompt).

Linux alternative: Ubuntu 22.04/24.04, **2 vCPU / 4 GB RAM** or more, Docker already installed.

```bash
# Git + Azure CLI on the VM (not on your PC)
sudo apt-get update && sudo apt-get install -y git curl openssl
curl -sL https://aka.ms/InstallAzureCLIDeb | sudo bash
az extension add --name containerapp --upgrade
az extension add --name application-insights --upgrade

# Let your user run docker without sudo (log out and back in afterwards)
sudo usermod -aG docker $USER

# Get the code
git clone https://github.com/<your-github-user>/clipstream.git
cd clipstream
```

Open these inbound ports in the VM's firewall / network security group:
**80** (Kubernetes ingress), **8080** (Docker Compose app), **10000** (Azurite, Compose only), **8089** (Locust UI).
On an Azure VM: `az vm open-port -g <vm-rg> -n <vm-name> --port 80,8080,10000,8089 --priority 900`.

✅ **Check:** `docker version` and `az version` both print versions.

---

## Part 3 – Run the whole stack with Docker Compose (on the VM)

This proves the containers work together before touching Azure: Postgres, Azurite (local Blob
emulator), the Django API and the React/Nginx frontend.

```bash
cd ~/clipstream
cp .env.example .env
nano .env        # set PUBLIC_HOST=<VM public IP>, change both passwords
docker compose up -d --build
docker compose ps                 # all services "running"/"healthy"
docker compose logs -f backend    # Ctrl+C to stop following
```

Open `http://<VM-IP>:8080` → sign up → upload a short MP4 → like → comment.

Useful commands:
```bash
docker compose up -d --scale backend=3      # 3 API replicas (Nginx discovers them within ~10 s)
for i in $(seq 6); do curl -s http://localhost:8080/api/health/; echo; done # different "instance" values = load balancing
docker compose exec backend python manage.py createsuperuser                # then open /admin
docker compose exec db psql -U clipstream -c "select id,title,like_count,comment_count from videos_video;"
docker compose down            # stop (data kept)   |   docker compose down -v   # stop and delete data
```

✅ **Check:** upload works and the video plays; `/api/health/` shows several instance names after scaling.
📸 **Evidence:** `docker compose ps` output, the app in the browser, the round-robin health output, the psql query.

---

## Part 4 – Provision Azure (from the VM)

### 4.1 Sign in and save your settings
**Azure Cloud Shell (recommended):** portal.azure.com → `>_` icon → **Bash** → *Mount storage account*
→ *We will create a storage account for you* (a few pence per month; keeps your files between sessions).
You are already signed in. (On a Linux VM instead: `az login --use-device-code`.)
```bash
az account show -o table            # confirm "Azure for Students"
```
Create a settings file you can `source` in every new terminal (pick a region in 4.2 first if needed):
```bash
cat > ~/clipstream-azure.env <<EOF
export LOCATION=uksouth
export SUFFIX=$RANDOM$RANDOM
export RG=rg-clipstream
EOF
cat >> ~/clipstream-azure.env <<'EOF'
export ACR=acrclipstream$SUFFIX
export STORAGE=stclipstream$SUFFIX
export PG=pg-clipstream-$SUFFIX
export LAW=law-clipstream
export APPI=appi-clipstream
export ACA_ENV=cae-clipstream
export API_APP=clipstream-api
export SWA=swa-clipstream
export LANG_NAME=lang-clipstream-$SUFFIX
export VISION_NAME=vision-clipstream-$SUFFIX
EOF
source ~/clipstream-azure.env && echo "$ACR $STORAGE $PG"
```

### 4.2 Check which regions your subscription allows
Azure for Students subscriptions usually carry an *Allowed locations* policy.
```bash
az policy assignment list --query "[].{name:name, display:displayName}" -o table
# For the assignment that looks like "Allowed locations" / "Allowed resource deployment regions":
az policy assignment show --name <name-from-above> --query parameters -o json
```
Use one of the listed regions as `LOCATION` (edit `~/clipstream-azure.env`, then `source` it again).

### 4.3 Register resource providers (first use of a subscription only)
```bash
for p in Microsoft.App Microsoft.OperationalInsights Microsoft.Insights Microsoft.ContainerRegistry \
         Microsoft.DBforPostgreSQL Microsoft.Storage Microsoft.CognitiveServices Microsoft.Web; do
  az provider register --namespace $p; done
```

### 4.4 Resource group, container registry, monitoring
```bash
az group create -n $RG -l $LOCATION

az acr create -g $RG -n $ACR --sku Basic --admin-enabled true
ACR_PASSWORD=$(az acr credential show -n $ACR --query "passwords[0].value" -o tsv)

az monitor log-analytics workspace create -g $RG -n $LAW -l $LOCATION
az monitor log-analytics workspace update -g $RG -n $LAW --quota 0.15   # daily ingestion cap (GB) = cost guard
LAW_ID=$(az monitor log-analytics workspace show -g $RG -n $LAW --query customerId -o tsv)
LAW_KEY=$(az monitor log-analytics workspace get-shared-keys -g $RG -n $LAW --query primarySharedKey -o tsv)
LAW_RID=$(az monitor log-analytics workspace show -g $RG -n $LAW --query id -o tsv)
az monitor app-insights component create -g $RG -a $APPI -l $LOCATION --workspace $LAW_RID
APPI_CONN=$(az monitor app-insights component show -g $RG -a $APPI --query connectionString -o tsv)
```

### 4.5 Blob Storage (private container)
```bash
az storage account create -g $RG -n $STORAGE -l $LOCATION --sku Standard_LRS --kind StorageV2 \
  --min-tls-version TLS1_2 --allow-blob-public-access false
STORAGE_CONN=$(az storage account show-connection-string -g $RG -n $STORAGE -o tsv)
az storage container create --name media --public-access off --connection-string "$STORAGE_CONN"
```

### 4.6 PostgreSQL Flexible Server
> 💷 Burstable **B1ms** is the smallest tier. Check in *Cost Management* whether your subscription
> receives the free monthly allowance for it; otherwise it costs roughly £10–15/month while running.
> Stop it when you are not working: `az postgres flexible-server stop -g $RG -n $PG`.
```bash
PG_PASSWORD="Cs$(openssl rand -hex 16)"
az postgres flexible-server create -g $RG -n $PG -l $LOCATION \
  --tier Burstable --sku-name Standard_B1ms --storage-size 32 --version 16 \
  --admin-user clipadmin --admin-password "$PG_PASSWORD" \
  --public-access 0.0.0.0 --high-availability Disabled --yes      # 0.0.0.0 = allow Azure services
az postgres flexible-server db create -g $RG -s $PG -d clipstream
DATABASE_URL="postgres://clipadmin:${PG_PASSWORD}@${PG}.postgres.database.azure.com:5432/clipstream?sslmode=require"

# allow the VM to connect (for migrations and for Kubernetes in Part 6).
# Run `curl https://api.ipify.org` ON THE VM and paste the result here
# (in Cloud Shell, curl would return Cloud Shell's address, not the VM's).
VM_IP=<VM-public-IP>
az postgres flexible-server firewall-rule create -g $RG --name $PG --rule-name vm \
  --start-ip-address $VM_IP --end-ip-address $VM_IP
```

### 4.7 Azure AI services (free F0 tier)
```bash
az cognitiveservices account create -g $RG -n $LANG_NAME -l $LOCATION --kind TextAnalytics \
  --sku F0 --custom-domain $LANG_NAME --yes
az cognitiveservices account create -g $RG -n $VISION_NAME -l $LOCATION --kind ComputerVision \
  --sku F0 --custom-domain $VISION_NAME --yes
LANG_ENDPOINT=$(az cognitiveservices account show -g $RG -n $LANG_NAME --query properties.endpoint -o tsv)
LANG_KEY=$(az cognitiveservices account keys list -g $RG -n $LANG_NAME --query key1 -o tsv)
VISION_ENDPOINT=$(az cognitiveservices account show -g $RG -n $VISION_NAME --query properties.endpoint -o tsv)
VISION_KEY=$(az cognitiveservices account keys list -g $RG -n $VISION_NAME --query key1 -o tsv)
```
If you get an error about *Responsible AI terms*, create the same resource once in the Azure Portal
(tick the acknowledgement), then re-run the `show`/`keys` commands. Only one F0 resource of each kind
is allowed per subscription.

### 4.8 Save the secrets on the VM (never commit this file)
```bash
DJANGO_SECRET=$(openssl rand -base64 48 | tr -d '\n/+=')
cat > ~/clipstream-secrets.env <<EOF
export ACR_PASSWORD='$ACR_PASSWORD'
export APPI_CONN='$APPI_CONN'
export STORAGE_CONN='$STORAGE_CONN'
export PG_PASSWORD='$PG_PASSWORD'
export DATABASE_URL='$DATABASE_URL'
export LANG_ENDPOINT='$LANG_ENDPOINT'
export LANG_KEY='$LANG_KEY'
export VISION_ENDPOINT='$VISION_ENDPOINT'
export VISION_KEY='$VISION_KEY'
export DJANGO_SECRET='$DJANGO_SECRET'
export LAW_ID='$LAW_ID'
export LAW_KEY='$LAW_KEY'
export VM_IP='$VM_IP'
EOF
chmod 600 ~/clipstream-secrets.env
# In a new terminal later:  source ~/clipstream-azure.env ~/clipstream-secrets.env
```

### 4.9 First image, database migration and admin user (Docker on the VM)
**Windows VM (Command Prompt, in the `clipstream` folder)** – print the values in Cloud Shell first
with `echo $ACR; echo $ACR_PASSWORD; echo $DATABASE_URL`, then paste them below:
```cmd
set ACR=<acr-name>
docker login %ACR%.azurecr.io -u %ACR% -p <ACR_PASSWORD>
docker build -t %ACR%.azurecr.io/clipstream-api:v1 backend
docker push %ACR%.azurecr.io/clipstream-api:v1
docker run --rm -e "DATABASE_URL=<DATABASE_URL>" -e DJANGO_SECRET_KEY=x %ACR%.azurecr.io/clipstream-api:v1 python manage.py migrate
docker run --rm -it -e "DATABASE_URL=<DATABASE_URL>" -e DJANGO_SECRET_KEY=x %ACR%.azurecr.io/clipstream-api:v1 python manage.py createsuperuser
```
Linux VM equivalent:
```bash
cd ~/clipstream
az acr login -n $ACR
docker build -t $ACR.azurecr.io/clipstream-api:v1 backend
docker push $ACR.azurecr.io/clipstream-api:v1

docker run --rm -e DATABASE_URL="$DATABASE_URL" -e DJANGO_SECRET_KEY=x \
  $ACR.azurecr.io/clipstream-api:v1 python manage.py migrate
docker run --rm -it -e DATABASE_URL="$DATABASE_URL" -e DJANGO_SECRET_KEY=x \
  $ACR.azurecr.io/clipstream-api:v1 python manage.py createsuperuser
```

### 4.10 Azure Container Apps (the production API)
```bash
az containerapp env create -g $RG -n $ACA_ENV -l $LOCATION \
  --logs-workspace-id $LAW_ID --logs-workspace-key $LAW_KEY

az containerapp create -g $RG -n $API_APP --environment $ACA_ENV \
  --image $ACR.azurecr.io/clipstream-api:v1 \
  --registry-server $ACR.azurecr.io --registry-username $ACR --registry-password "$ACR_PASSWORD" \
  --target-port 8000 --ingress external \
  --cpu 0.5 --memory 1.0Gi --min-replicas 0 --max-replicas 5 \
  --scale-rule-name http-concurrency --scale-rule-type http --scale-rule-http-concurrency 20 \
  --secrets django-secret="$DJANGO_SECRET" database-url="$DATABASE_URL" storage-conn="$STORAGE_CONN" \
            lang-key="$LANG_KEY" vision-key="$VISION_KEY" appi-conn="$APPI_CONN" \
  --env-vars DJANGO_SECRET_KEY=secretref:django-secret DATABASE_URL=secretref:database-url \
             AZURE_STORAGE_CONNECTION_STRING=secretref:storage-conn AZURE_STORAGE_CONTAINER=media \
             AZURE_LANGUAGE_ENDPOINT=$LANG_ENDPOINT AZURE_LANGUAGE_KEY=secretref:lang-key \
             AZURE_VISION_ENDPOINT=$VISION_ENDPOINT AZURE_VISION_KEY=secretref:vision-key \
             APPLICATIONINSIGHTS_CONNECTION_STRING=secretref:appi-conn \
             DJANGO_ALLOWED_HOSTS=.azurecontainerapps.io NUM_PROXIES=1

API_FQDN=$(az containerapp show -g $RG -n $API_APP --query properties.configuration.ingress.fqdn -o tsv)
echo "export API_FQDN=$API_FQDN" >> ~/clipstream-azure.env
curl https://$API_FQDN/api/health/ready/       # first call may take ~10 s (scale from zero)
```
Health probes in the portal: *Container App → Containers → Health probes* → liveness `/api/health/`,
readiness `/api/health/ready/`, port 8000.

### 4.11 Static Web Apps (the production frontend)
```bash
az staticwebapp create -g $RG -n $SWA -l westeurope --sku Free
SWA_HOST=$(az staticwebapp show -g $RG -n $SWA --query defaultHostname -o tsv)
SWA_TOKEN=$(az staticwebapp secrets list -g $RG -n $SWA --query properties.apiKey -o tsv)
echo "export SWA_HOST=$SWA_HOST" >> ~/clipstream-azure.env
echo "SWA deployment token (for GitHub secret): $SWA_TOKEN"
```
*Static Web Apps only exists in a few regions (westeurope, westus2, centralus, eastus2, eastasia).*
If the region policy blocks all of them, use the fallback in **Appendix A**.

### 4.12 Allow the frontend origin (CORS) on the API and on Blob Storage
```bash
az containerapp update -g $RG -n $API_APP \
  --set-env-vars CORS_ALLOWED_ORIGINS=https://$SWA_HOST CSRF_TRUSTED_ORIGINS=https://$API_FQDN
# Second origin = where the Kubernetes deployment is opened in the browser (Part 6):
# http://localhost on a Windows VM with Docker Desktop, or http://<VM-IP> on a Linux VM.
az storage cors add --services b --methods GET HEAD PUT OPTIONS \
  --origins "https://$SWA_HOST" "http://localhost" "http://localhost:8081" --allowed-headers "*" --exposed-headers "*" \
  --max-age 3600 --connection-string "$STORAGE_CONN"
```

✅ **Check:** `curl https://$API_FQDN/api/videos/` returns `{"next":null,"previous":null,"results":[]}`.
📸 **Evidence:** resource group in the Portal (all resources listed), Container App *Revisions* page.

---

## Part 5 – Connect GitHub Actions to Azure (CI/CD)

### 5.1 Identity for the pipeline (OIDC – no password stored in GitHub)
```bash
GH_REPO=<your-github-user>/clipstream
az identity create -g $RG -n id-github-clipstream
CLIENT_ID=$(az identity show -g $RG -n id-github-clipstream --query clientId -o tsv)
PRINCIPAL_ID=$(az identity show -g $RG -n id-github-clipstream --query principalId -o tsv)
az role assignment create --assignee-object-id $PRINCIPAL_ID --assignee-principal-type ServicePrincipal \
  --role Contributor --scope $(az group show -n $RG --query id -o tsv)
az identity federated-credential create -g $RG --identity-name id-github-clipstream --name github-main \
  --issuer https://token.actions.githubusercontent.com --subject repo:$GH_REPO:ref:refs/heads/main \
  --audiences api://AzureADTokenExchange
az identity federated-credential create -g $RG --identity-name id-github-clipstream --name github-production \
  --issuer https://token.actions.githubusercontent.com --subject repo:$GH_REPO:environment:production \
  --audiences api://AzureADTokenExchange
echo "AZURE_CLIENT_ID=$CLIENT_ID"
echo "AZURE_TENANT_ID=$(az account show --query tenantId -o tsv)"
echo "AZURE_SUBSCRIPTION_ID=$(az account show --query id -o tsv)"
echo "API_BASE_URL=https://$API_FQDN/api"; echo "ACR_NAME=$ACR"; echo "PG_SERVER=$PG"
```

### 5.2 Add secrets and variables in GitHub
Repository → **Settings → Secrets and variables → Actions**.

| Secrets tab | Value |
|---|---|
| `AZURE_CLIENT_ID` | printed above |
| `AZURE_TENANT_ID` | printed above |
| `AZURE_SUBSCRIPTION_ID` | printed above |
| `DATABASE_URL` | `echo $DATABASE_URL` |
| `SWA_DEPLOYMENT_TOKEN` | the token from 4.11 |

| Variables tab | Value |
|---|---|
| `ACR_NAME` | e.g. `acrclipstream12345` |
| `RESOURCE_GROUP` | `rg-clipstream` |
| `CONTAINER_APP` | `clipstream-api` |
| `PG_SERVER` | e.g. `pg-clipstream-12345` |
| `API_BASE_URL` | `https://<API_FQDN>/api` |

### 5.3 Run the pipeline
GitHub → **Actions → CI/CD → Run workflow** (branch `main`), or push any commit.

✅ **Check:** all six jobs are green; `https://<SWA_HOST>` shows ClipStream and you can sign up,
upload, play, like and comment; the Container App has a new revision named after the commit.
📸 **Evidence:** the pipeline graph, the *Deploy new revision* and *Smoke test* logs, ACR
*Repositories → clipstream-api* tags (commit SHAs), the live site.

**Recommended workflow from now on** (shows professional source control in your history):
```bash
git checkout -b feature/<name>      # make a change
git commit -m "feat: ..."           # conventional commits: feat / fix / docs / test / ci / perf
git push -u origin feature/<name>   # open a Pull Request → tests run → merge → auto-deploy
```

---

## Part 6 – Advanced topology: Kubernetes (k3s) on the VM

k3s is a lightweight, certified Kubernetes distribution. It includes **metrics-server** (needed
by the HPA) and the **Traefik** ingress controller. The cluster uses the *same* images (ACR),
database (Azure PostgreSQL) and media storage (Blob) as the PaaS deployment – only the compute
layer changes, which lets you compare PaaS autoscaling with Kubernetes orchestration.

```bash
source ~/clipstream-azure.env ~/clipstream-secrets.env
curl -sfL https://get.k3s.io | sh -s - --write-kubeconfig-mode 644
export KUBECONFIG=/etc/rancher/k3s/k3s.yaml
echo 'export KUBECONFIG=/etc/rancher/k3s/k3s.yaml' >> ~/.bashrc
kubectl get nodes                      # STATUS Ready

cd ~/clipstream
kubectl apply -f k8s/00-namespace.yaml
kubectl -n clipstream create secret docker-registry acr-pull \
  --docker-server=$ACR.azurecr.io --docker-username=$ACR --docker-password="$ACR_PASSWORD"
kubectl -n clipstream create secret generic backend-secrets \
  --from-literal=DJANGO_SECRET_KEY="$DJANGO_SECRET" \
  --from-literal=DATABASE_URL="$DATABASE_URL" \
  --from-literal=AZURE_STORAGE_CONNECTION_STRING="$STORAGE_CONN" \
  --from-literal=AZURE_LANGUAGE_ENDPOINT="$LANG_ENDPOINT" --from-literal=AZURE_LANGUAGE_KEY="$LANG_KEY" \
  --from-literal=AZURE_VISION_ENDPOINT="$VISION_ENDPOINT" --from-literal=AZURE_VISION_KEY="$VISION_KEY" \
  --from-literal=APPLICATIONINSIGHTS_CONNECTION_STRING="$APPI_CONN"

sed -i "s/REPLACE_WITH_VM_PUBLIC_IP/$VM_IP/g" k8s/10-configmap.yaml
sed -i "s/<ACR_NAME>/$ACR/g" k8s/20-backend.yaml k8s/30-frontend.yaml
kubectl apply -f k8s/
kubectl -n clipstream get pods,svc,hpa,ingress
```
(The `clipstream-web` image is pushed by the pipeline in Part 5. To build it by hand instead:
`docker build -t $ACR.azurecr.io/clipstream-web:latest frontend && docker push $ACR.azurecr.io/clipstream-web:latest`.)

Open `http://<VM-IP>/` – the same app, now served by Kubernetes.

### Demonstrations to record
| Demo | Commands | What it proves |
|---|---|---|
| Load balancing | `for i in $(seq 10); do curl -s http://$VM_IP/api/health/; echo; done` | Requests spread across pods (different `instance`) |
| Self-healing | Terminal 1: `kubectl -n clipstream get pods -w` · Terminal 2: `kubectl -n clipstream delete pod <a-backend-pod>` | ReplicaSet immediately recreates the pod |
| Autoscaling | Terminal 1: `kubectl -n clipstream get hpa backend -w` · run Locust (Part 7) against `http://$VM_IP` | HPA adds pods as CPU rises, removes them after load stops |
| Rolling update / rollback | `kubectl -n clipstream set image deployment/backend api=$ACR.azurecr.io/clipstream-api:<commit-sha>` → `kubectl -n clipstream rollout status deployment/backend` → `kubectl -n clipstream rollout undo deployment/backend` | Zero-downtime release and instant rollback |
| Readiness | `kubectl -n clipstream describe pod <pod>` (Events) | Pods receive traffic only when the DB is reachable |

📸 **Evidence:** `kubectl get pods -o wide`, the HPA watch output while scaling, the pod being recreated.

> **AKS instead of k3s (optional):** the same manifests work on AKS. A one-node `Standard_B2s`
> cluster costs money per hour – create it, record the demo, and delete it the same day:
> `az aks create -g $RG -n aks-clipstream --node-count 1 --node-vm-size Standard_B2s --tier free --attach-acr $ACR --generate-ssh-keys`
> then `az aks get-credentials -g $RG -n aks-clipstream`, change `ingressClassName` (see `k8s/50-ingress.yaml`),
> and finally `az aks delete -g $RG -n aks-clipstream --yes --no-wait`.

---

## Part 7 – Load testing with Locust (run on the VM)

Raise the API rate limits while testing (all Locust users share the VM's IP address):
```bash
az containerapp update -g $RG -n $API_APP --set-env-vars THROTTLE_ANON=100000/min THROTTLE_USER=100000/min
```
Upload a few videos first so the feed has content. Then:
```bash
cd ~/clipstream && mkdir -p loadtests/results
# Interactive UI at http://<VM-IP>:8089
docker run --rm -p 8089:8089 -v "$PWD/loadtests:/mnt/locust" locustio/locust \
  -f /mnt/locust/locustfile.py --host https://$API_FQDN
# Headless run that saves CSV results (example: 100 users, +10/s, 5 minutes)
docker run --rm -v "$PWD/loadtests:/mnt/locust" locustio/locust -f /mnt/locust/locustfile.py \
  --host https://$API_FQDN --headless -u 100 -r 10 -t 5m --csv /mnt/locust/results/aca-100u
```
While it runs, watch scaling: Portal → Container App → **Metrics** (*Replica count*, *Requests*,
*CPU*) and **Revisions and replicas**; Application Insights → **Performance** and **Live metrics**.
Afterwards restore the limits:
`az containerapp update -g $RG -n $API_APP --set-env-vars THROTTLE_ANON=300/min THROTTLE_USER=600/min`.

The baseline → optimisation → re-test analysis is done in Stage 11 using these CSV files.

---

## Part 8 – Cost control and clean-up

| When | Command |
|---|---|
| Not working today | `az postgres flexible-server stop -g $RG -n $PG` (start: `... start ...`; auto-restarts after 7 days) |
| Keep API cheap | keep `--min-replicas 0` (scale to zero); set `1` only for the demo recording |
| Kubernetes finished | `/usr/local/bin/k3s-uninstall.sh` on the VM |
| Check spend | Portal → **Cost Management → Cost analysis**; create a **Budget** with an e-mail alert at £10 |
| After marks are released | `az group delete -n $RG --yes` (deletes everything in this guide) |

---

## Troubleshooting

| Symptom | Likely cause | Fix |
|---|---|---|
| `RequestDisallowedByPolicy` when creating a resource | Region/SKU blocked by the student policy | Use a region from 4.2; for SWA see Appendix A |
| Upload fails: *Network error … CORS* | Storage CORS missing the site origin | Re-run the `az storage cors add` command in 4.12 with the exact origin (scheme + host, no trailing slash) |
| Browser console: *blocked by CORS policy* on `/api/...` | `CORS_ALLOWED_ORIGINS` on the API is wrong | `az containerapp update ... --set-env-vars CORS_ALLOWED_ORIGINS=https://<swa-host>` |
| API returns **400 Bad Request** for every call | Host not in `DJANGO_ALLOWED_HOSTS` | Add the host (Container Apps: `.azurecontainerapps.io`; k8s: VM IP in the ConfigMap, then `kubectl -n clipstream rollout restart deployment/backend`) |
| `/api/health/ready/` returns 503 | Database unreachable | Server stopped? (`az postgres flexible-server start`) Firewall rule for this client? Correct `DATABASE_URL`? |
| Pods `ImagePullBackOff` | Wrong ACR name/credentials or image not pushed | `kubectl -n clipstream describe pod <pod>`; recreate `acr-pull` secret; check ACR repositories |
| HPA shows `<unknown>/60%` | Metrics not ready yet | Wait 1–2 min; `kubectl top pods -n clipstream` must work |
| Pipeline `azure/login` fails with *AADSTS700213 / no matching federated identity* | Federated credential subject does not match | Repo name/branch/environment must match exactly (`repo:user/clipstream:ref:refs/heads/main` and `...:environment:production`) |
| Comments always "unknown" sentiment / no AI tags | AI endpoint/key not set or F0 quota exceeded | Check env vars on the Container App; the app keeps working without AI by design |
| `429 Too Many Requests` during load tests | Rate limiting | Raise `THROTTLE_ANON` / `THROTTLE_USER` as in Part 7 |

---

## Appendix A – Frontend without Static Web Apps (if SWA regions are blocked)

Host the React/Nginx image as a second Container App in an allowed region. The browser calls the
API directly (same as with SWA), so the image is built with the API's full URL:
```bash
docker build -t $ACR.azurecr.io/clipstream-web:aca --build-arg VITE_API_BASE_URL=https://$API_FQDN/api frontend
docker push $ACR.azurecr.io/clipstream-web:aca
az containerapp create -g $RG -n clipstream-web --environment $ACA_ENV \
  --image $ACR.azurecr.io/clipstream-web:aca \
  --registry-server $ACR.azurecr.io --registry-username $ACR --registry-password "$ACR_PASSWORD" \
  --target-port 80 --ingress external --cpu 0.25 --memory 0.5Gi --min-replicas 0 --max-replicas 2 \
  --env-vars BACKEND_UPSTREAM=127.0.0.1:9      # proxy unused in this mode
WEB_FQDN=$(az containerapp show -g $RG -n clipstream-web --query properties.configuration.ingress.fqdn -o tsv)
```
Then use `https://$WEB_FQDN` wherever this guide says `https://$SWA_HOST` (CORS in 4.12), and in
`.github/workflows/ci-cd.yml` replace the `deploy-frontend` job's last step with an
`az containerapp update -n clipstream-web --image ...` step.
