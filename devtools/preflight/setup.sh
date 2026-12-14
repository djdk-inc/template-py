#!/usr/bin/env bash
# The cloud environment's setup script (directive 35): paste it whole into the environment's setup script field.
# It runs as root once per fresh container, in the folder holding the session's repo checkouts, before Claude starts.
# It needs no secret and no GitHub token: everything comes from the checkouts already cloned. It never fails the
# container: a step that cannot run is skipped and preflight, run again by each repo's SessionStart hook, names it.
# A download whose sha256 differs from its pin is not installed, and its tool's name goes to
# $PREFLIGHT_STATE/setup-failures (default /var/lib/preflight), which preflight reports red. git and gh come from
# conda-forge as an explicit list of package files, each with its sha256, which micromamba checks before linking.
set -u
export PATH="$HOME/.local/bin:$HOME/.bun/bin:$PATH"
state=${PREFLIGHT_STATE:-/var/lib/preflight}
mkdir -p "$state" 2>/dev/null; : > "$state/setup-failures" 2>/dev/null
failed() { echo "$1" >> "$state/setup-failures" 2>/dev/null; }
fetch() { curl -fsSL -o "$3" "$2" || return 1; echo "$4  $3" | sha256sum -c --quiet >/dev/null 2>&1 && return 0; failed "$1"; rm -f "$3"; return 1; }
uvt=uv-x86_64-unknown-linux-gnu.tar.gz uvsum=aab924fd522efd06f1c5f3b93a243864fc453132c94b2dc49f1371b528a4b967
command -v uv >/dev/null 2>&1 || (mkdir -p "$HOME/.local/bin" /tmp/uv-dl && cd /tmp/uv-dl &&
  fetch uv "https://github.com/astral-sh/uv/releases/download/0.11.32/$uvt" "$uvt" "$uvsum" &&
  tar -xzf "$uvt" --strip-components=1 -C "$HOME/.local/bin") >/dev/null 2>&1 || true
mm=micromamba-2.10.0-0.tar.bz2 mmsum=9a97976244929bbae28fb1fae504e74a3e7e6d1932870e3a03321f01b7fbd07b
tools=${PREFLIGHT_DEVTOOLS:-/opt/devtools} bin=${PREFLIGHT_BIN:-/usr/local/bin} cf=https://conda.anaconda.org/conda-forge
recent() { "$1" --version 2>/dev/null | grep -Eq ' 2\.(4[5-9]|[5-9][0-9])'; }
if ! recent git; then
  recent "$tools/bin/git" || (mkdir -p "$tools-mm" && cd "$tools-mm" &&
    fetch micromamba "$cf/linux-64/$mm" "$mm" "$mmsum" && tar -xjf "$mm" bin/micromamba &&
    cat > git-gh.txt <<EXPLICIT &&
@EXPLICIT
$cf/linux-64/gh-2.107.0-hfc2019e_0.conda#sha256:32ac183c4315e9fa431050a39045c986fb310d8ce70e0326bd2c2dc82ba1dae3
$cf/linux-64/libzlib-1.3.2-hc0fcb76_4.conda#sha256:0b0ff174da9faea7d76cbb844cc6bc566a1bb2ab7a03d1d4d2959ea984d247c3
$cf/linux-64/libgomp-16.2.0-he0feb66_8.conda#sha256:66aa3729152f1bad108959d3000dd2bdb21115cf0a126a74c8b063acc8af5edd
$cf/linux-64/zstd-1.6.0-h5c3369b_0.conda#sha256:9be09472e95d66a2785b4cea74e7705b3da1e31202d5fcf6127aaa4d8557eb61
$cf/linux-64/_openmp_mutex-4.5-20_gnu.conda#sha256:1dd3fffd892081df9726d7eb7e0dea6198962ba775bd88842135a4ddb4deb3c9
$cf/linux-64/libgcc-16.2.0-ha9f2e26_8.conda#sha256:95d27d2942f5fc6e381bfd5e3113476aa67e92a79f74c482685fb423cc114618
$cf/linux-64/ncurses-6.6-hdb14827_1.conda#sha256:5d46557214ed184381dafe835b7c94a474a1c3b307a08a250b1ea4779b44ffb3
$cf/linux-64/libev-4.33-h280c20c_3.conda#sha256:e4418f68d01a6307c4431b585c71b584f40189877364e542ee87deb777f5e85b
$cf/linux-64/keyutils-1.6.3-h7cc23a3_1.conda#sha256:dd053c96dcb0dcfd59422aefea9d2fe937a190167f34fba7893ec1e10a7e8963
$cf/linux-64/libgcc-ng-16.2.0-h69a702a_8.conda#sha256:d45c4de71f45a5b423c642c2e3ab0aea1d60979e8c0b18c89b93fa26d69df0ea
$cf/linux-64/c-ares-1.34.9-hebe6cf0_0.conda#sha256:bd95dd25b80b5c4faf5349542377bf89b2794e23d0f7aa7f1c431e4f3b633f3c
$cf/linux-64/libstdcxx-16.2.0-h934c35e_8.conda#sha256:c5b1574a8f1a09ef5bd949726861969e096cd6196e28bb423776156c4dc2a399
$cf/linux-64/bzip2-1.0.8-hda65f42_10.conda#sha256:1a0d382c515ebf55f8ee1f38c8b81bc95af5c2acc42ad53b66bc5df932032f96
$cf/linux-64/libiconv-1.18-h0cb94f2_3.conda#sha256:f943117edb9cd4d9c61cc972eee5a34291dc55ea7a6e9e38da104995841cbcb6
$cf/linux-64/libexpat-2.11.0-hd2095e1_0.conda#sha256:f81a13d80aa62aa6cba1ab54cce5262eea4f2a05979a0c35d0fe979f0ea94600
$cf/linux-64/libxcrypt-4.4.38-h280c20c_0.conda#sha256:f7e9292dd219a6435bbb1223da9586c3e70d66d169c5a92f08db3f2127df04e9
$cf/linux-64/libedit-3.1.20260512-pl5321h373387f_0.conda#sha256:45301f14f4eb66da57cfaf2d265f3eeee73f8b07e99614ee3afc5b26eea91126
$cf/linux-64/libstdcxx-ng-16.2.0-hdf11a46_8.conda#sha256:2c525067909369b2ff89e6c84db040ecf2ec7d00c3a970d51621062aae11d03c
$cf/linux-64/pcre2-10.49-h8b3dc9c_0.conda#sha256:63784a2dd0231cf8944b31a781b4ebab48954a94cd455d13585874370e46b658
$cf/linux-64/perl-5.44.0-1_h7cc23a3_perl5.conda#sha256:43afad1c27c24ccc40d98461ab7e1648ccac876421a8783167861ae19c4edc83
$cf/linux-64/icu-75.1-he02047a_0.conda#sha256:71e750d509f5fa3421087ba88ef9a7b9be11c53174af3aa4d06aff4c18b38e8e
$cf/linux-64/libpsl-0.23.1-hb13e988_3.conda#sha256:9a3d2028b192108768a0109b3c4dd4b742bc757277e4be1a046a7a3280314a7d
$cf/noarch/ca-certificates-2026.11.20-hbd8a1cb_0.conda#sha256:8c104262bf331b14478e36c6cedd63b558d4b7ff96f218742a91878353edeed1
$cf/linux-64/openssl-3.6.5-h781a0a9_0.conda#sha256:9c1533f1cf784f0e250919c0c9762d0b0e6bc727a79290ffb7cea1ceca1d038c
$cf/linux-64/libssh2-1.11.1-h1814cea_3.conda#sha256:b797f345ab2f93a79650d3ff867564aec7ee1b2b68fe694e07d893aa15f330f1
$cf/linux-64/krb5-1.22.3-hcdfc7bb_1.conda#sha256:371de7877c5bd7298e7aa4c541b8d401166e142de7c21baef8b631e1c53647b5
$cf/linux-64/libnghttp2-1.71.0-hc5e5977_1.conda#sha256:cbb356cce0fad6599de5aca00f1830c0a695e905c32ee6ae5c76af0df0eee152
$cf/linux-64/libcurl-8.24.0-h4c5f8ca_0.conda#sha256:17b711741def9240527ec039955382e4207363a6b6a94d1169ac770ed8dffd0a
$cf/linux-64/git-2.56.1-pl5440hd619e0c_1.conda#sha256:05b4facad933b473f1f993a86000bba1afe7899abe851256880588f850f1f6ff
EXPLICIT
    { bin/micromamba create -y -p "$tools" --override-channels -f git-gh.txt > create.log 2>&1 ||
      grep -o '^[^ ]*\.conda tarball has incorrect SHA256' create.log | sed -E 's/^(gh)-.*/\1/; t; s/.*/git/' | sort -u |
      while read -r t; do failed "$t"; done; }) >/dev/null 2>&1
  if recent "$tools/bin/git"; then ln -sf "$tools/bin/git" "$bin/git" 2>/dev/null; fi
  if ! command -v gh >/dev/null 2>&1 && [ -x "$tools/bin/gh" ]; then ln -sf "$tools/bin/gh" "$bin/gh" 2>/dev/null; fi
fi
for d in */; do
  d=${d%/}
  if [ -d "$d/.git" ]; then git -C "$d" remote set-head origin --auto >/dev/null 2>&1 || true; fi
  if [ "$(git -C "$d" rev-parse --is-shallow-repository 2>/dev/null)" = true ]; then git -C "$d" fetch -q --unshallow origin >/dev/null 2>&1 || true; fi
  if [ -f "$d/uv.lock" ]; then (cd "$d" && uv sync --locked --quiet >/dev/null 2>&1) || true; fi
  if [ -f "$d/scripts/setup.py" ]; then (cd "$d" && uv run --frozen --quiet python scripts/setup.py >/dev/null 2>&1) || true; fi
  if [ -f "$d/bun.lock" ] && command -v bun >/dev/null 2>&1; then
    (cd "$d" && bun install --frozen-lockfile --silent >/dev/null 2>&1) || true
  fi
done
# The dev tools come from the template-py commit devtools/preflight.toml [devtools] pins, never the checkout head, and
# their dependencies from that commit's devtools/uv.lock with hashes. The tree is loaded through a .pth and each console
# script is a small wrapper, so nothing is built and nothing resolves fresh. The installed commit goes to
# $state/devtools-commit, which preflight compares with the pin; a pin that cannot install is named devtools in
# setup-failures.
devhome=${PREFLIGHT_DEVHOME:-/opt/development-tools}
devtools() {
  [ -n "$1" ] || return 1
  git -C template-py cat-file -e "$1^{commit}" 2>/dev/null || git -C template-py fetch -q origin "$1" || return 1
  rm -rf "$devhome.new" && mkdir -p "$devhome.new/src" || return 1
  git -C template-py archive "$1" devtools | tar -x --strip-components=1 -C "$devhome.new/src" || return 1
  uv export --frozen --no-dev --hashes --no-emit-project --quiet --project "$devhome.new/src" -o "$devhome.new/req.txt" || return 1
  (cd "$devhome.new/src" && uv venv -q "$devhome.new/venv") || return 1
  py="$devhome.new/venv/bin/python"
  if grep -q '^[a-zA-Z0-9]' "$devhome.new/req.txt"; then
    uv pip install -q --python "$py" --require-hashes -r "$devhome.new/req.txt" || return 1
  fi
  rm -rf "$devhome" && mv "$devhome.new" "$devhome" && py="$devhome/venv/bin/python" || return 1
  "$py" -c 'import sysconfig, sys; open(sysconfig.get_path("purelib") + "/devtools.pth", "w").write(sys.argv[1] + "\n")' "$devhome/src" || return 1
  mkdir -p "$HOME/.local/bin"
  sed -n '/^\[project\.scripts\]/,/^\[/s/^\([A-Za-z0-9_-]*\) *= *"\([A-Za-z0-9_.]*\):\([A-Za-z0-9_]*\)".*/\1 \2 \3/p' "$devhome/src/pyproject.toml" |
    while read -r name module func; do
      printf '#!%s\nimport sys\nfrom %s import %s\nsys.exit(%s())\n' "$py" "$module" "$func" "$func" > "$devhome/venv/bin/$name" &&
        chmod +x "$devhome/venv/bin/$name" && ln -sf "$devhome/venv/bin/$name" "$HOME/.local/bin/$name"
    done
  echo "$1" > "$devhome/COMMIT"
}
if [ -d template-py ]; then
  devpin=$(sed -n '/^\[devtools\]/,/^\[/s/^commit *= *"\([0-9a-f]\{40\}\)".*/\1/p' template-py/devtools/preflight.toml 2>/dev/null | head -1)
  rm -f "$state/devtools-commit" 2>/dev/null
  if (devtools "$devpin") >/dev/null 2>&1; then echo "$devpin" > "$state/devtools-commit" 2>/dev/null; else failed devtools; rm -rf "$devhome.new"; fi
fi
# One ruff on PATH: the version template-py's uv.lock pins, so a bare ruff never disagrees with the gate's.
if [ -x template-py/.venv/bin/ruff ]; then ln -sf "$PWD/template-py/.venv/bin/ruff" "$HOME/.local/bin/ruff"; fi
for d in */; do
  if [ -d "$d/.git" ] && command -v preflight >/dev/null 2>&1; then (cd "$d" && preflight --hook) 2>&1 | sed "s|^|${d%/}: |" || true; fi
done > /tmp/preflight.txt 2>&1
echo "setup: $(command -v git) $(git --version 2>/dev/null || echo 'git missing'), needs 2.45+"
ghv=$(gh --version 2>/dev/null | head -1)
echo "setup: ${ghv:-gh missing}"
green=$(grep -c "preflight: PASS" /tmp/preflight.txt) red=$(grep -c "preflight: FAIL" /tmp/preflight.txt)
echo "preflight: $green repo(s) green, $red red, details in /tmp/preflight.txt"
grep ": preflight FAIL" /tmp/preflight.txt || true
