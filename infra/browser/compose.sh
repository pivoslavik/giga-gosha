#!/bin/sh
set -eu

browser_repo_dir="$(realpath "$(dirname "$0")/../..")"
export BROWSER_SECCOMP_PROFILE="$browser_repo_dir/infra/browser/seccomp_profile.json"

exec docker compose \
    --env-file "$browser_repo_dir/.env" \
    --env-file "$browser_repo_dir/infra/browser/.env" \
    -f "$browser_repo_dir/infra/browser/compose.yaml" \
    "$@"
