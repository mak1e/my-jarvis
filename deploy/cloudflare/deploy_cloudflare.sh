#!/usr/bin/env bash
set -euo pipefail

# One-command deploy of the My-JARVIS Cloudflare Edge Worker.
# Usage:
#   CLOUDFLARE_API_TOKEN=... ./deploy/cloudflare/deploy_cloudflare.sh [--origin https://my-jarvis-xxxx-uc.a.run.app]

ORIGIN_URL="${ORIGIN_URL:-}"
while [[ $# -gt 0 ]]; do
  case "$1" in
    --origin) ORIGIN_URL="$2"; shift 2 ;;
    -h|--help)
      echo "Usage: $0 [--origin <CLOUD_RUN_OR_TUNNEL_URL>]"
      exit 0
      ;;
    *) echo "Unknown flag: $1" >&2; exit 1 ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

echo "==> Deploying My-JARVIS Edge Worker via Wrangler..."
if [[ -n "$ORIGIN_URL" ]]; then
  wrangler deploy --var "ORIGIN_URL:${ORIGIN_URL}"
else
  wrangler deploy
fi
