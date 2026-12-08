#!/bin/sh
set -eu
ROOT=$(CDPATH= cd -- "$(dirname -- "$0")/../.." && pwd)
export BROWSER_SECCOMP_PROFILE="$ROOT/infra/browser/seccomp_profile.json"
exec docker compose --env-file "$ROOT/.env" --env-file "$ROOT/infra/auth/.env" -f "$ROOT/infra/auth/compose.yaml" "$@"
