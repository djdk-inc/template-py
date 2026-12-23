#!/usr/bin/env bash
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
args=(--repository=djdk-inc --location=us-west1 --project=djdk-inc)
pkg=devtools

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/dist" "$work/back"

uv build --wheel --out-dir "$work/dist" "$here" >/dev/null
wheels=("$work"/dist/devtools-*-py3-none-any.whl)
[ -f "${wheels[0]}" ] || { echo "publish-devtools: build produced no wheel" >&2; exit 1; }
file=$(basename "${wheels[0]}")
printf '%s' "$file" > "$work/dist/latest.txt"

gcloud artifacts versions delete current "${args[@]}" --package="$pkg" --quiet >/dev/null 2>&1 || true
for name in "$file" latest.txt; do
  gcloud artifacts generic upload "${args[@]}" --package="$pkg" --version=current --source="$work/dist/$name" >/dev/null
  gcloud artifacts generic download "${args[@]}" --package="$pkg" --version=current --name="$name" --destination="$work/back" >/dev/null
  cmp "$work/dist/$name" "$work/back/$name"
done
echo "published $pkg current ($file)"
