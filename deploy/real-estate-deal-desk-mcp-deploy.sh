#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET=""
DRY_RUN=false
IMAGE="${CONTAINER_IMAGE:-real-estate-deal-desk-mcp:latest}"
REGION="${CLOUD_REGION:-us-east-1}"

usage() {
  cat <<'EOF'
Usage: real-estate-deal-desk-mcp-deploy.sh --target <aws|azure|gcp> [--dry-run] [--image <image>] [--region <region>]

Options:
  --target <aws|azure|gcp>   Target cloud runtime (required)
  --dry-run                  Validate manifest and print deployment commands without executing
  --image <image>            Container image URI (default: real-estate-deal-desk-mcp:latest)
  --region <region>          Target cloud region (default: us-east-1)
  -h, --help                 Show this help message
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --target)
      TARGET="${2:-}"
      shift 2
      ;;
    --dry-run)
      DRY_RUN=true
      shift
      ;;
    --image)
      IMAGE="${2:-}"
      shift 2
      ;;
    --region)
      REGION="${2:-}"
      shift 2
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "ERROR: Unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

if [[ -z "${TARGET}" ]]; then
  echo "ERROR: --target is required (aws|azure|gcp)." >&2
  usage >&2
  exit 2
fi

run_cmd() {
  if [[ "${DRY_RUN}" == "true" ]]; then
    printf '[DRY-RUN] %s\n' "$*"
  else
    "$@"
  fi
}

case "${TARGET}" in
  aws)
    MANIFEST="${SCRIPT_DIR}/aws-ecs-task-def.json"
    [[ -f "${MANIFEST}" ]] || { echo "ERROR: Missing manifest ${MANIFEST}" >&2; exit 1; }
    if [[ "${DRY_RUN}" == "false" ]] && ! command -v aws >/dev/null 2>&1; then
      echo "ERROR: aws CLI not found in PATH." >&2
      exit 1
    fi
    echo "Deploying ${IMAGE} to AWS ECS/Fargate (region=${REGION}, manifest=${MANIFEST})"
    run_cmd aws ecs register-task-definition --region "${REGION}" --cli-input-json "file://${MANIFEST}"
    run_cmd aws ecs update-service --region "${REGION}" --cluster "${AWS_ECS_CLUSTER:-deal-desk-cluster}" --service "${AWS_ECS_SERVICE:-real-estate-deal-desk-mcp}" --task-definition real-estate-deal-desk-mcp --force-new-deployment
    ;;
  azure)
    MANIFEST="${SCRIPT_DIR}/azure-container-app.yaml"
    [[ -f "${MANIFEST}" ]] || { echo "ERROR: Missing manifest ${MANIFEST}" >&2; exit 1; }
    if [[ "${DRY_RUN}" == "false" ]] && ! command -v az >/dev/null 2>&1; then
      echo "ERROR: az CLI not found in PATH." >&2
      exit 1
    fi
    echo "Deploying ${IMAGE} to Azure Container Apps (region=${REGION}, manifest=${MANIFEST})"
    run_cmd az containerapp update --name real-estate-deal-desk-mcp --resource-group "${AZURE_RESOURCE_GROUP:-deal-desk-rg}" --yaml "${MANIFEST}"
    ;;
  gcp)
    MANIFEST="${SCRIPT_DIR}/gcp-cloud-run.yaml"
    [[ -f "${MANIFEST}" ]] || { echo "ERROR: Missing manifest ${MANIFEST}" >&2; exit 1; }
    if [[ "${DRY_RUN}" == "false" ]] && ! command -v gcloud >/dev/null 2>&1; then
      echo "ERROR: gcloud CLI not found in PATH." >&2
      exit 1
    fi
    echo "Deploying ${IMAGE} to Google Cloud Run (region=${REGION}, manifest=${MANIFEST})"
    run_cmd gcloud run services replace "${MANIFEST}" --region "${REGION}" --platform managed
    ;;
  *)
    echo "ERROR: Unsupported --target '${TARGET}'. Expected aws, azure, or gcp." >&2
    exit 2
    ;;
esac

echo "Deployment workflow completed (target=${TARGET}, dry_run=${DRY_RUN})."
