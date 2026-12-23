#!/usr/bin/env bash
# The cloud environment's setup script. A fresh session downloads setup:current from the djdk-inc Artifact
# Registry (generic repo, us-west1; devtools/publish-setup.sh replaces it) with plain curl, the Default environment's network secret supplying the credential,
# and runs it as root in the folder holding the session's repo checkouts. It needs no other secret and no template-py
# checkout. uv, git, gh and the dev tools install only from that registry, each pinned by sha256 below except devtools, which floats on template-py main; a download
# whose sha256 differs is not installed and its package name goes to $PREFLIGHT_STATE/setup-failures (default
# /var/lib/preflight), which preflight reports red. When $FR_BRANCH (work/fr-<n>-<slug>, set by the start card) is set, each
# checkout is put on that branch: checked out if it exists on origin, else made from the default branch and pushed; the
# default branch is never touched, and a branch that cannot be made is recorded as fr-branch. The branch may also be the first argument (setup.sh work/fr-<n>-<slug>), for a session whose environment the start card cannot set. It also installs `secrets` (pinned like the rest) onto $bin, so `secrets get NAME` works in any fresh shell. It never fails the container: a step that cannot run is skipped.
set -u
FR_BRANCH=${FR_BRANCH:-${1:-}}
export PATH="$HOME/.local/bin:$HOME/.bun/bin:$PATH"
state=${PREFLIGHT_STATE:-/var/lib/preflight}
registry=${PREFLIGHT_REGISTRY:-https://artifactregistry.googleapis.com/download/v1/projects/djdk-inc/locations/us-west1/repositories/djdk-inc/files}
tools=${PREFLIGHT_DEVTOOLS:-/opt/devtools} bin=${PREFLIGHT_BIN:-/usr/local/bin}
devhome=${PREFLIGHT_DEVHOME:-/opt/development-tools}
dl=$(mktemp -d "${TMPDIR:-/tmp}/setup.XXXXXX") || exit 0
trap 'rm -rf "$dl"' EXIT
mkdir -p "$state" 2>/dev/null; : > "$state/setup-failures" 2>/dev/null
sum256() { sha256sum "$@" 2>/dev/null || shasum -a 256 "$@"; }
failed() { grep -qx "$1" "$state/setup-failures" 2>/dev/null || echo "$1" >> "$state/setup-failures" 2>/dev/null; }
pins=$(cat <<'PINS'
uv 0.11.32 uv-x86_64-unknown-linux-gnu.tar.gz aab924fd522efd06f1c5f3b93a243864fc453132c94b2dc49f1371b528a4b967
micromamba 2.10.0 micromamba-2.10.0-0.tar.bz2 9a97976244929bbae28fb1fae504e74a3e7e6d1932870e3a03321f01b7fbd07b
gh 2.107.0 gh-2.107.0-hfc2019e_0.conda 32ac183c4315e9fa431050a39045c986fb310d8ce70e0326bd2c2dc82ba1dae3
git 2.56.1 libzlib-1.3.2-hc0fcb76_4.conda 0b0ff174da9faea7d76cbb844cc6bc566a1bb2ab7a03d1d4d2959ea984d247c3
git 2.56.1 libgomp-16.2.0-he0feb66_8.conda 66aa3729152f1bad108959d3000dd2bdb21115cf0a126a74c8b063acc8af5edd
git 2.56.1 zstd-1.6.0-h5c3369b_0.conda 9be09472e95d66a2785b4cea74e7705b3da1e31202d5fcf6127aaa4d8557eb61
git 2.56.1 _openmp_mutex-4.5-20_gnu.conda 1dd3fffd892081df9726d7eb7e0dea6198962ba775bd88842135a4ddb4deb3c9
git 2.56.1 libgcc-16.2.0-ha9f2e26_8.conda 95d27d2942f5fc6e381bfd5e3113476aa67e92a79f74c482685fb423cc114618
git 2.56.1 ncurses-6.6-hdb14827_1.conda 5d46557214ed184381dafe835b7c94a474a1c3b307a08a250b1ea4779b44ffb3
git 2.56.1 libev-4.33-h280c20c_3.conda e4418f68d01a6307c4431b585c71b584f40189877364e542ee87deb777f5e85b
git 2.56.1 keyutils-1.6.3-h7cc23a3_1.conda dd053c96dcb0dcfd59422aefea9d2fe937a190167f34fba7893ec1e10a7e8963
git 2.56.1 libgcc-ng-16.2.0-h69a702a_8.conda d45c4de71f45a5b423c642c2e3ab0aea1d60979e8c0b18c89b93fa26d69df0ea
git 2.56.1 c-ares-1.34.9-hebe6cf0_0.conda bd95dd25b80b5c4faf5349542377bf89b2794e23d0f7aa7f1c431e4f3b633f3c
git 2.56.1 libstdcxx-16.2.0-h934c35e_8.conda c5b1574a8f1a09ef5bd949726861969e096cd6196e28bb423776156c4dc2a399
git 2.56.1 bzip2-1.0.8-hda65f42_10.conda 1a0d382c515ebf55f8ee1f38c8b81bc95af5c2acc42ad53b66bc5df932032f96
git 2.56.1 libiconv-1.18-h0cb94f2_3.conda f943117edb9cd4d9c61cc972eee5a34291dc55ea7a6e9e38da104995841cbcb6
git 2.56.1 libexpat-2.11.0-hd2095e1_0.conda f81a13d80aa62aa6cba1ab54cce5262eea4f2a05979a0c35d0fe979f0ea94600
git 2.56.1 libxcrypt-4.4.38-h280c20c_0.conda f7e9292dd219a6435bbb1223da9586c3e70d66d169c5a92f08db3f2127df04e9
git 2.56.1 libedit-3.1.20260512-pl5321h373387f_0.conda 45301f14f4eb66da57cfaf2d265f3eeee73f8b07e99614ee3afc5b26eea91126
git 2.56.1 libstdcxx-ng-16.2.0-hdf11a46_8.conda 2c525067909369b2ff89e6c84db040ecf2ec7d00c3a970d51621062aae11d03c
git 2.56.1 pcre2-10.49-h8b3dc9c_0.conda 63784a2dd0231cf8944b31a781b4ebab48954a94cd455d13585874370e46b658
git 2.56.1 perl-5.44.0-1_h7cc23a3_perl5.conda 43afad1c27c24ccc40d98461ab7e1648ccac876421a8783167861ae19c4edc83
git 2.56.1 icu-75.1-he02047a_0.conda 71e750d509f5fa3421087ba88ef9a7b9be11c53174af3aa4d06aff4c18b38e8e
git 2.56.1 libpsl-0.23.1-hb13e988_3.conda 9a3d2028b192108768a0109b3c4dd4b742bc757277e4be1a046a7a3280314a7d
git 2.56.1 ca-certificates-2026.11.20-hbd8a1cb_0.conda 8c104262bf331b14478e36c6cedd63b558d4b7ff96f218742a91878353edeed1
git 2.56.1 openssl-3.6.5-h781a0a9_0.conda 9c1533f1cf784f0e250919c0c9762d0b0e6bc727a79290ffb7cea1ceca1d038c
git 2.56.1 libssh2-1.11.1-h1814cea_3.conda b797f345ab2f93a79650d3ff867564aec7ee1b2b68fe694e07d893aa15f330f1
git 2.56.1 krb5-1.22.3-hcdfc7bb_1.conda 371de7877c5bd7298e7aa4c541b8d401166e142de7c21baef8b631e1c53647b5
git 2.56.1 libnghttp2-1.71.0-hc5e5977_1.conda cbb356cce0fad6599de5aca00f1830c0a695e905c32ee6ae5c76af0df0eee152
git 2.56.1 libcurl-8.24.0-h4c5f8ca_0.conda 17b711741def9240527ec039955382e4207363a6b6a94d1169ac770ed8dffd0a
git 2.56.1 git-2.56.1-pl5440hd619e0c_1.conda 05b4facad933b473f1f993a86000bba1afe7899abe851256880588f850f1f6ff
secrets 0.1.0 secrets cac8f20688910ced841e3777b0c6388102993eb2392a3e3cd2dc987f352a1787
pyyaml 6.0.4 pyyaml-6.0.4-py3-none-any.whl e8a4ec55a2195788e14fa851f2e8e874dcce40f8c3c0da986f76ebc60ef70dce
PINS
)
fetch() {
  local ok=0 pkg ver file sum
  mkdir -p "$dl/$1"
  while read -r pkg ver file sum; do
    [ "$pkg" = "$1" ] || continue
    curl -fsSL -o "$dl/$pkg/$file" "$registry/$pkg:$ver:$file:download?alt=media" || { failed "$pkg"; return 1; }
    [ "$(sum256 "$dl/$pkg/$file" | cut -d" " -f1)" = "$sum" ] || { failed "$pkg"; rm -f "$dl/$pkg/$file"; return 1; }
    ok=1
  done <<< "$pins"
  [ "$ok" = 1 ]
}
if ! command -v uv >/dev/null 2>&1; then
  (mkdir -p "$HOME/.local/bin" && fetch uv && tar -xzf "$dl"/uv/*.tar.gz --strip-components=1 -C "$HOME/.local/bin") >/dev/null 2>&1 || true
fi
recent() { "$1" --version 2>/dev/null | grep -Eq ' 2\.(4[5-9]|[5-9][0-9])'; }
if ! recent git; then
  recent "$tools/bin/git" || (fetch micromamba && fetch gh && fetch git && mkdir -p "$dl/mm" && tar -xjf "$dl"/micromamba/*.tar.bz2 -C "$dl/mm" bin/micromamba &&
    { echo "@EXPLICIT"; for f in "$dl"/gh/* "$dl"/git/*; do echo "file://$f#sha256:$(sum256 "$f" | cut -d" " -f1)"; done; } > "$dl/explicit.txt" &&
    MAMBA_ROOT_PREFIX="$dl/root" "$dl/mm/bin/micromamba" create -y --offline -p "$tools" --override-channels -f "$dl/explicit.txt") >/dev/null 2>&1 || true
  if recent "$tools/bin/git"; then ln -sf "$tools/bin/git" "$bin/git" 2>/dev/null; fi
  if ! command -v gh >/dev/null 2>&1 && [ -x "$tools/bin/gh" ]; then ln -sf "$tools/bin/gh" "$bin/gh" 2>/dev/null; fi
fi
secrets_tool() {
  fetch secrets || return 1
  mkdir -p "$bin" 2>/dev/null
  install -m 0755 "$dl/secrets/secrets" "$bin/secrets" 2>/dev/null || { mkdir -p "$HOME/.local/bin" && install -m 0755 "$dl/secrets/secrets" "$HOME/.local/bin/secrets"; }
}
(secrets_tool) >/dev/null 2>&1 || failed secrets
fr_branch() {
  local re='^work/fr-[0-9]+-[a-z0-9-]+$' base
  [[ $FR_BRANCH =~ $re ]] || return 1
  base=$(git symbolic-ref --short refs/remotes/origin/HEAD 2>/dev/null); base=${base#origin/}; base=${base:-main}
  if git fetch -q origin "+refs/heads/$FR_BRANCH:refs/remotes/origin/$FR_BRANCH" 2>/dev/null; then
    git show-ref --verify -q "refs/heads/$FR_BRANCH" && git checkout -q "$FR_BRANCH" || git checkout -q -b "$FR_BRANCH" --track "origin/$FR_BRANCH"
  else
    git fetch -q origin "$base" || return 1
    { git show-ref --verify -q "refs/heads/$FR_BRANCH" && git checkout -q "$FR_BRANCH" || git checkout -q -b "$FR_BRANCH" "origin/$base"; } &&
      git push -q -u origin "$FR_BRANCH"
  fi
}
for d in */; do
  d=${d%/}
  if [ -d "$d/.git" ]; then git -C "$d" remote set-head origin --auto >/dev/null 2>&1 || true; fi
  if [ "$(git -C "$d" rev-parse --is-shallow-repository 2>/dev/null)" = true ]; then git -C "$d" fetch -q --unshallow origin >/dev/null 2>&1 || true; fi
  if [ -n "${FR_BRANCH:-}" ] && [ -d "$d/.git" ]; then (cd "$d" && fr_branch) >/dev/null 2>&1 || failed fr-branch; fi
  if [ -f "$d/uv.lock" ]; then (cd "$d" && uv sync --locked --quiet >/dev/null 2>&1) || true; fi
  if [ -f "$d/scripts/setup.py" ]; then (cd "$d" && uv run --frozen --quiet python scripts/setup.py >/dev/null 2>&1) || true; fi
  if [ -f "$d/bun.lock" ] && command -v bun >/dev/null 2>&1; then
    (cd "$d" && bun install --frozen-lockfile --silent >/dev/null 2>&1) || true
  fi
done
devsource=${PREFLIGHT_DEVTOOLS_SOURCE:-git+https://github.com/djdk-inc/template-py@main#subdirectory=devtools}
published_devtools() {
  local base="$registry/devtools:current:" name
  mkdir -p "$dl/devtools"
  curl -fsSL -o "$dl/devtools/latest.txt" "${base}latest.txt:download?alt=media" || return 1
  name=$(cat "$dl/devtools/latest.txt")
  [[ $name =~ ^devtools-[0-9A-Za-z.+]+-py3-none-any\.whl$ ]] || return 1
  curl -fsSL -o "$dl/devtools/$name" "$base$name:download?alt=media" || return 1
  printf '%s' "$dl/devtools/$name"
}
devtools() {
  local wheel python="$devhome/venv/bin/python"
  fetch pyyaml || return 1
  { [ ! -e "$devhome" ] || mv "$devhome" "$dl/previous-devhome"; } && mkdir -p "$devhome" || return 1
  UV_PYTHON_DOWNLOADS=never uv venv -q "$devhome/venv" || return 1
  echo "$pins" | while read -r pkg ver file sum; do
    [ "$pkg" != pyyaml ] || echo "$pkg @ file://$dl/$pkg/$file --hash=sha256:$sum"
  done > "$dl/requirements.txt"
  uv pip install -q --python "$python" --no-index --no-deps --require-hashes -r "$dl/requirements.txt" || return 1
  if ! uv pip install -q --no-cache --no-deps --python "$python" --default-index "$pyindex" "devtools @ $devsource"; then
    wheel=$(published_devtools) && uv pip install -q --no-deps --python "$python" --default-index "$pyindex" "$wheel" || return 1
    failed devtools-not-from-main
  fi
  mkdir -p "$HOME/.local/bin"
  sed -n '/^\[console_scripts\]/,/^\[/s/^\([A-Za-z0-9_-]*\) *=.*/\1/p' "$devhome"/venv/lib/python*/site-packages/devtools-*.dist-info/entry_points.txt |
    while read -r name; do ln -sf "$devhome/venv/bin/$name" "$HOME/.local/bin/$name"; ln -sf "$devhome/venv/bin/$name" "$bin/$name" 2>/dev/null || true; done
  sed -n 's/^Version: //p' "$devhome"/venv/lib/python*/site-packages/devtools-*.dist-info/METADATA > "$state/devtools-version"
}
pyindex=${PREFLIGHT_PYTHON_INDEX:-https://us-west1-python.pkg.dev/djdk-inc/python/simple/}
rm -f "$state/devtools-version" 2>/dev/null
(devtools) >/dev/null 2>&1 || { failed devtools; rm -rf "$devhome"; }
baseline_ready=0 baseline_red=0
if ! compgen -G "*/baseline.toml" >/dev/null; then
  :
elif (uv tool install --quiet --upgrade --default-index "$pyindex" baseline) >/dev/null 2>&1; then
  for d in */; do
    d=${d%/}
    [ -f "$d/baseline.toml" ] || continue
    if (cd "$d" && baseline setup && baseline check) >/dev/null 2>&1; then baseline_ready=$((baseline_ready + 1)); else baseline_red=$((baseline_red + 1)); failed "baseline-$d"; fi
  done
else
  failed baseline
fi
command -v python3 >/dev/null 2>&1 || failed python3
for d in */; do
  if [ -d "$d/.git" ] && command -v preflight >/dev/null 2>&1; then (cd "$d" && preflight --hook) 2>&1 | sed "s|^|${d%/}: |" || true; fi
done > "${TMPDIR:-/tmp}/preflight.txt" 2>&1
echo "setup: $(command -v git) $(git --version 2>/dev/null || echo 'git missing'), needs 2.45+"
if [ -n "${FR_BRANCH:-}" ]; then for d in */; do [ -d "$d/.git" ] && echo "setup: ${d%/} on $(git -C "$d" rev-parse --abbrev-ref HEAD 2>/dev/null)"; done; fi
ghv=$(gh --version 2>/dev/null | head -1)
echo "setup: ${ghv:-gh missing}"
green=$(grep -c "preflight: PASS" "${TMPDIR:-/tmp}/preflight.txt") red=$(grep -c "preflight: FAIL" "${TMPDIR:-/tmp}/preflight.txt")
echo "baseline: $baseline_ready repo(s) ready, $baseline_red red"
echo "preflight: $green repo(s) green, $red red, details in ${TMPDIR:-/tmp}/preflight.txt"
grep ": preflight FAIL" "${TMPDIR:-/tmp}/preflight.txt" || true
