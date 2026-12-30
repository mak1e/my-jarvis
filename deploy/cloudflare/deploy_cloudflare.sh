#!/usr/bin/env bash
set -euo pipefail

# One-command deploy of the My-JARVIS Cloudflare Edge Worker.
# Usage:
#   ./deploy/cloudflare/deploy_cloudflare.sh [--env live|uat|dev] [--origin https://my-jarvis-xxxx-ts.a.run.app]

ORIGIN_URL="${ORIGIN_URL:-}"
CF_ENV="${CF_ENV:-live}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --origin) ORIGIN_URL="$2"; shift 2 ;;
    --env) CF_ENV="$2"; shift 2 ;;
    -h|--help)
      echo "Usage: $0 [--env live|uat|dev] [--origin <CLOUD_RUN_OR_TUNNEL_URL>]"
      exit 0
      ;;
    *) echo "Unknown flag: $1" >&2; exit 1 ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

WRANGLER_ARGS=(deploy)
if [[ -n "$CF_ENV" ]]; then
  WRANGLER_ARGS+=(--env "$CF_ENV")
fi
if [[ -n "$ORIGIN_URL" ]]; then
  WRANGLER_ARGS+=(--var "ORIGIN_URL:${ORIGIN_URL}")
fi

echo "==> Deploying My-JARVIS Edge Worker (env=${CF_ENV}) via Wrangler..."
npx --yes wrangler "${WRANGLER_ARGS[@]}"
