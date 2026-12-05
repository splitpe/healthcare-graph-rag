#!/usr/bin/env bash
# Deploys the container to Azure Container Apps with Cosmos DB, Blob Storage and Redis.
# Requires: az CLI logged in. NOT executed in the authoring sandbox - run it yourself.
set -euo pipefail
RG=${RG:-rg-healthrag}; LOC=${LOC:-eastus}; SUF=${SUF:-$RANDOM}
ACR=acrhealthrag$SUF; COSMOS=cosmos-healthrag-$SUF; STG=sthealthrag$SUF; ENVN=cae-healthrag; APP=healthrag-api; REDIS=redis-healthrag-$SUF
az group create -n $RG -l $LOC
az acr create -n $ACR -g $RG --sku Basic --admin-enabled true
az cosmosdb create -n $COSMOS -g $RG --kind GlobalDocumentDB --default-consistency-level Session
az storage account create -n $STG -g $RG -l $LOC --sku Standard_LRS
az storage container create --account-name $STG -n clinical-docs
az redis create -n $REDIS -g $RG -l $LOC --sku Basic --vm-size c0
az acr build -r $ACR -t healthrag:latest .
az containerapp env create -n $ENVN -g $RG -l $LOC
COSMOS_EP=$(az cosmosdb show -n $COSMOS -g $RG --query documentEndpoint -o tsv)
COSMOS_KEY=$(az cosmosdb keys list -n $COSMOS -g $RG --query primaryMasterKey -o tsv)
STG_CS=$(az storage account show-connection-string -n $STG -g $RG -o tsv)
REDIS_URL="rediss://:$(az redis list-keys -n $REDIS -g $RG --query primaryKey -o tsv)@$REDIS.redis.cache.windows.net:6380/0"
az containerapp create -n $APP -g $RG --environment $ENVN --image $ACR.azurecr.io/healthrag:latest \
  --registry-server $ACR.azurecr.io --registry-username $ACR --registry-password "$(az acr credential show -n $ACR --query passwords[0].value -o tsv)" \
  --target-port 8000 --ingress external --min-replicas 2 --max-replicas 10 \
  --scale-rule-name http-concurrency --scale-rule-type http --scale-rule-http-concurrency 50 \
  --cpu 1.0 --memory 2Gi \
  --secrets cosmos-key="$COSMOS_KEY" stg-cs="$STG_CS" redis-url="$REDIS_URL" anthropic-key="${ANTHROPIC_API_KEY:-}" \
  --env-vars COSMOS_ENDPOINT=$COSMOS_EP COSMOS_KEY=secretref:cosmos-key BLOB_CONNECTION_STRING=secretref:stg-cs \
             REDIS_URL=secretref:redis-url ANTHROPIC_API_KEY=secretref:anthropic-key
az storage blob upload-batch --connection-string "$STG_CS" -d clinical-docs --destination-path hospital-001 -s data/sample
echo "URL: https://$(az containerapp show -n $APP -g $RG --query properties.configuration.ingress.fqdn -o tsv)"
