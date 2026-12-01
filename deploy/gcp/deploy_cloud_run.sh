#!/usr/bin/env bash
set -euo pipefail

# One-command deployment of My-JARVIS (Stanford OpenJarvis) to Google Cloud Run.
# Usage:
#   ./deploy/gcp/deploy_cloud_run.sh --project YOUR_GCP_PROJECT_ID [--region us-central1] [--service my-jarvis] [--gpu] [--bucket my-jarvis-data]

PROJECT_ID="${GCP_PROJECT_ID:-}"
REGION="${GCP_REGION:-us-central1}"
SERVICE_NAME="${CLOUD_RUN_SERVICE:-my-jarvis}"
REPO_NAME="${ARTIFACT_REPO:-my-jarvis}"
USE_GPU="false"
DATA_BUCKET=""
ACCESS_TOKEN="${MY_JARVIS_ACCESS_TOKEN:-}"

while [[ $# -gt 0 ]]; do
  case "$1" in
    --project) PROJECT_ID="$2"; shift 2 ;;
    --region) REGION="$2"; shift 2 ;;
    --service) SERVICE_NAME="$2"; shift 2 ;;
    --bucket) DATA_BUCKET="$2"; shift 2 ;;
    --token) ACCESS_TOKEN="$2"; shift 2 ;;
    --gpu) USE_GPU="true"; shift ;;
    -h|--help)
      echo "Usage: $0 --project <GCP_PROJECT_ID> [--region us-central1] [--service my-jarvis] [--bucket <GCS_BUCKET>] [--token <ACCESS_TOKEN>] [--gpu]"
      exit 0
      ;;
    *) echo "Unknown flag: $1" >&2; exit 1 ;;
  esac
done

GCLOUD_BIN="$(command -v gcloud || echo /home/antigravity/.local/google-cloud-sdk/bin/gcloud)"
if [[ ! -x "$GCLOUD_BIN" ]]; then
  echo "Error: gcloud CLI not found." >&2
  exit 1
fi

if [[ -z "$PROJECT_ID" ]]; then
  PROJECT_ID="$("$GCLOUD_BIN" config get-value project 2>/dev/null || true)"
fi
if [[ -z "$PROJECT_ID" || "$PROJECT_ID" == "(unset)" ]]; then
  echo "Error: Pass --project <GCP_PROJECT_ID> or set GCP_PROJECT_ID." >&2
  exit 1
fi

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

echo "==> Target GCP Project: $PROJECT_ID | Region: $REGION | Service: $SERVICE_NAME | GPU: $USE_GPU"
"$GCLOUD_BIN" config set project "$PROJECT_ID" --quiet

echo "==> Enabling required GCP APIs (Cloud Run, Cloud Build, Artifact Registry, Secret Manager)..."
"$GCLOUD_BIN" services enable \
  run.googleapis.com \
  cloudbuild.googleapis.com \
  artifactregistry.googleapis.com \
  secretmanager.googleapis.com \
  --project "$PROJECT_ID"

echo "==> Ensuring Artifact Registry Docker repository '$REPO_NAME' exists..."
if ! "$GCLOUD_BIN" artifacts repositories describe "$REPO_NAME" --location="$REGION" --project="$PROJECT_ID" >/dev/null 2>&1; then
  "$GCLOUD_BIN" artifacts repositories create "$REPO_NAME" \
    --repository-format=docker \
    --location="$REGION" \
    --description="My-JARVIS (Stanford OpenJarvis) container images" \
    --project="$PROJECT_ID"
fi

# Generate or store MY_JARVIS_ACCESS_TOKEN in Secret Manager
SECRET_NAME="${SERVICE_NAME}-access-token"
if [[ -z "$ACCESS_TOKEN" ]]; then
  if ! "$GCLOUD_BIN" secrets describe "$SECRET_NAME" --project="$PROJECT_ID" >/dev/null 2>&1; then
    ACCESS_TOKEN="$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')"
    echo "==> Generated new MY_JARVIS_ACCESS_TOKEN and saving to Secret Manager ($SECRET_NAME)..."
    printf '%s' "$ACCESS_TOKEN" | "$GCLOUD_BIN" secrets create "$SECRET_NAME" \
      --data-file=- --replication-policy=automatic --project="$PROJECT_ID"
  else
    echo "==> Reusing existing Secret Manager token ($SECRET_NAME)."
  fi
else
  if ! "$GCLOUD_BIN" secrets describe "$SECRET_NAME" --project="$PROJECT_ID" >/dev/null 2>&1; then
    printf '%s' "$ACCESS_TOKEN" | "$GCLOUD_BIN" secrets create "$SECRET_NAME" \
      --data-file=- --replication-policy=automatic --project="$PROJECT_ID"
  else
    printf '%s' "$ACCESS_TOKEN" | "$GCLOUD_BIN" secrets versions add "$SECRET_NAME" \
      --data-file=- --project="$PROJECT_ID"
  fi
fi

# Grant default Compute Engine service account access to the secret
PROJECT_NUMBER="$("$GCLOUD_BIN" projects describe "$PROJECT_ID" --format='value(projectNumber)')"
COMPUTE_SA="${PROJECT_NUMBER}-compute@developer.gserviceaccount.com"
"$GCLOUD_BIN" secrets add-iam-policy-binding "$SECRET_NAME" \
  --member="serviceAccount:${COMPUTE_SA}" \
  --role="roles/secretmanager.secretAccessor" \
  --project="$PROJECT_ID" --quiet >/dev/null

IMAGE_URI="${REGION}-docker.pkg.dev/${PROJECT_ID}/${REPO_NAME}/${SERVICE_NAME}:latest"
DOCKERFILE="deploy/my_jarvis/Dockerfile"
if [[ "$USE_GPU" == "true" ]]; then
  DOCKERFILE="deploy/my_jarvis/Dockerfile.gpu"
fi

echo "==> Building image $IMAGE_URI via Cloud Build ($DOCKERFILE)..."
CLOUDBUILD_TMP="$(mktemp /tmp/cloudbuild-myjarvis.XXXXXX.yaml)"
trap 'rm -f "$CLOUDBUILD_TMP"' EXIT
cat > "$CLOUDBUILD_TMP" <<EOF
steps:
  - name: 'gcr.io/cloud-builders/docker'
    args: ['build', '-f', '${DOCKERFILE}', '-t', '${IMAGE_URI}', '.']
images:
  - '${IMAGE_URI}'
EOF
"$GCLOUD_BIN" builds submit --config "$CLOUDBUILD_TMP" --project "$PROJECT_ID" .

# Assemble Cloud Run deploy flags
DEPLOY_ARGS=(
  run deploy "$SERVICE_NAME"
  --image "$IMAGE_URI"
  --region "$REGION"
  --project "$PROJECT_ID"
  --platform managed
  --allow-unauthenticated
  --port 8080
  --set-env-vars "MY_JARVIS_CLOUD_MODE=true,OPENJARVIS_HOME=/data"
  --set-secrets "MY_JARVIS_ACCESS_TOKEN=${SECRET_NAME}:latest"
  --min-instances 0
  --max-instances 3
)

# Optional cloud provider keys forwarded if present in local environment
EXTRA_ENVS=()
for var in VENICE_API_KEY ANTHROPIC_API_KEY OPENAI_API_KEY GEMINI_API_KEY DEEPSEEK_API_KEY OPENROUTER_API_KEY CLOUDFLARE_API_TOKEN CLOUDFLARE_ACCOUNT_ID; do
  if [[ -n "${!var:-}" ]]; then
    EXTRA_ENVS+=("${var}=${!var}")
  fi
done
if [[ ${#EXTRA_ENVS[@]} -gt 0 ]]; then
  JOINED="$(IFS=,; echo "${EXTRA_ENVS[*]}")"
  DEPLOY_ARGS+=(--update-env-vars "$JOINED")
fi

if [[ "$USE_GPU" == "true" ]]; then
  DEPLOY_ARGS+=(
    --gpu 1
    --gpu-type nvidia-l4
    --cpu 4
    --memory 16Gi
    --no-cpu-throttling
    --timeout 300
  )
else
  DEPLOY_ARGS+=(
    --cpu 1
    --memory 1Gi
    --timeout 120
  )
fi

if [[ -n "$DATA_BUCKET" ]]; then
  echo "==> Ensuring GCS persistence bucket gs://$DATA_BUCKET exists..."
  if ! "$GCLOUD_BIN" storage buckets describe "gs://${DATA_BUCKET}" --project="$PROJECT_ID" >/dev/null 2>&1; then
    "$GCLOUD_BIN" storage buckets create "gs://${DATA_BUCKET}" --location="$REGION" --project="$PROJECT_ID"
  fi
  DEPLOY_ARGS+=(
    --execution-environment gen2
    --add-volume "name=jarvis-data,type=cloud-storage,bucket=${DATA_BUCKET}"
    --add-volume-mount "volume=jarvis-data,mount-path=/data"
  )
fi

echo "==> Deploying to Google Cloud Run..."
"$GCLOUD_BIN" "${DEPLOY_ARGS[@]}"

SERVICE_URL="$("$GCLOUD_BIN" run services describe "$SERVICE_NAME" --region "$REGION" --project "$PROJECT_ID" --format='value(status.url)')"
echo ""
echo "=================================================================="
echo "J.A.R.V.I.S. deployed to Google Cloud Run!"
echo "URL:          ${SERVICE_URL}"
echo "Health check: ${SERVICE_URL}/healthz"
if [[ -n "$ACCESS_TOKEN" ]]; then
  echo "Access Token: ${ACCESS_TOKEN}"
  echo "(Saved in GCP Secret Manager as '${SECRET_NAME}')"
else
  echo "Access Token: gcloud secrets versions access latest --secret=${SECRET_NAME} --project=${PROJECT_ID}"
fi
echo "=================================================================="
