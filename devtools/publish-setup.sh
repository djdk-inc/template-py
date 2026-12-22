#!/usr/bin/env bash
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
args=(--repository=djdk-inc --location=us-west1 --project=djdk-inc --package=setup)
host=https://artifactregistry.googleapis.com
file=projects/djdk-inc/locations/us-west1/repositories/djdk-inc/files/setup:current:setup.sh

bash -n "$here/setup.sh"
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
cp "$here/setup.sh" "$work/setup.sh"

gcloud artifacts versions delete current "${args[@]}" --quiet >/dev/null 2>&1 || true
gcloud artifacts generic upload "${args[@]}" --version=current --source="$work/setup.sh" >/dev/null

token=$(gcloud auth print-access-token)
curl -fsSL -H "Authorization: Bearer $token" -o "$work/served.sh" "$host/download/v1/$file:download?alt=media"
cmp "$here/setup.sh" "$work/served.sh"
echo "published setup:current ($(shasum -a 256 "$here/setup.sh" | cut -c1-12))"
