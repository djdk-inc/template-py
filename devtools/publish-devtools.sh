#!/usr/bin/env bash
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
args=(--repository=djdk-inc --location=us-west1 --project=djdk-inc)
pkg=devtools

sum256() { shasum -a 256 "$1" | cut -d" " -f1; }

version=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$here/pyproject.toml" | head -1)
[ -n "$version" ] || { echo "publish-devtools: no version in $here/pyproject.toml" >&2; exit 1; }
file="devtools-$version-py3-none-any.whl"

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/dist" "$work/back"

uv build --wheel --out-dir "$work/dist" "$here" >/dev/null
[ -f "$work/dist/$file" ] || { echo "publish-devtools: build produced no $file" >&2; exit 1; }
sum=$(sum256 "$work/dist/$file")

existing=$(gcloud artifacts versions list "${args[@]}" --package="$pkg" --format='value(name)')
if printf '%s\n' "$existing" | sed 's|.*/||' | grep -qx "$version"; then
  gcloud artifacts generic download "${args[@]}" --package="$pkg" --version="$version" --name="$file" --destination="$work/back" >/dev/null
  if [ "$(sum256 "$work/back/$file")" != "$sum" ]; then
    echo "publish-devtools: $pkg $version already exists in the registry with different content; bump the version in pyproject.toml and uv.lock" >&2
    exit 1
  fi
  echo "publish-devtools: $pkg $version already published with this content"
else
  gcloud artifacts generic upload "${args[@]}" --package="$pkg" --version="$version" --source="$work/dist/$file" >/dev/null
  gcloud artifacts generic download "${args[@]}" --package="$pkg" --version="$version" --name="$file" --destination="$work/back" >/dev/null
  [ "$(sum256 "$work/back/$file")" = "$sum" ] || { echo "publish-devtools: downloaded $file differs from the upload" >&2; exit 1; }
fi

awk -v line="$pkg $version $file $sum" '/^devtools [^ ]+ [^ ]+ [0-9a-f]{64}$/ { print line; n++; next } { print } END { exit n != 1 }' \
  "$here/setup.sh" > "$work/setup.sh" || { echo "publish-devtools: no single devtools pin line in setup.sh" >&2; exit 1; }
cat "$work/setup.sh" > "$here/setup.sh"
bash -n "$here/setup.sh"
echo "published $pkg $version ($file, sha256 ${sum:0:12}); setup.sh pin rewritten"
