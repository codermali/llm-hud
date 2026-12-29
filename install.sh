#!/bin/sh
# A release installer fetches a pinned binary. Source checkouts build locally.
set -eu
embedded_tag='__LLM_HUD_TAG__'
fail() { printf '%s\n' "$*" >&2; exit 1; }
usage() { printf '%s\n' 'Usage: install.sh [--binary-only | --provider claude|codex|agy|kiro|kimi|all]'; }
binary_only=no
provider=all
case "$#:${1:-}" in
  0:) ;;
  1:--help|1:-h) usage; exit 0 ;;
  1:--binary-only) binary_only=yes ;;
  2:--provider)
    case "$2" in all|claude|codex|agy|kiro|kimi) provider=$2 ;; *) fail "Unknown provider" ;; esac ;;
  *) usage >&2; fail 'For a read-only preview use llm-hud install --dry-run. No installation performed.' ;;
esac

case "$(uname -s)" in
  Darwin) os=darwin ;;
  Linux) os=linux ;;
  MINGW*|MSYS*|CYGWIN*) os=windows ;;
  *) fail "Unsupported operating system" ;;
esac
case "$(uname -m)" in
  x86_64|amd64) arch=amd64 ;;
  arm64|aarch64) arch=arm64 ;;
  *) fail "Unsupported processor" ;;
esac
suffix=
if [ "$os" = windows ]; then suffix=.exe; fi
if [ -z "${HOME:-}" ] && { [ -z "${LLM_HUD_BIN_DIR:-}" ] || [ -z "${LLM_HUD_INSTALL_DIR:-}" ]; }; then
  fail "HOME is required to infer installation directories."
fi
bin_dir=${LLM_HUD_BIN_DIR:-"$HOME/.local/bin"}
install_dir=${LLM_HUD_INSTALL_DIR:-"$HOME/.local/share/llm-hud"}
if [ "$os" = windows ]; then
  bin_dir=$(cygpath -u "$bin_dir")
  install_dir=$(cygpath -u "$install_dir")
  LLM_HUD_BIN_DIR=$(cygpath -w "$bin_dir")
  LLM_HUD_INSTALL_DIR=$(cygpath -w "$install_dir")
else
  LLM_HUD_BIN_DIR=$bin_dir
  LLM_HUD_INSTALL_DIR=$install_dir
fi
export LLM_HUD_BIN_DIR LLM_HUD_INSTALL_DIR

stage=$(mktemp -d)
trap 'rm -rf -- "$stage"' EXIT
trap 'exit 1' INT HUP TERM
asset="llm-hud-$os-$arch$suffix"
exe="$stage/$asset"
source_dir=
case "$0" in */install.sh|install.sh)
  source_dir=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd -P) ;;
esac
if [ -n "${LLM_HUD_LOCAL_BINARY:-}" ]; then
  local_binary=$LLM_HUD_LOCAL_BINARY
  if [ "$os" = windows ]; then local_binary=$(cygpath -u "$local_binary"); fi
  cp "$local_binary" "$exe"
elif [ "$embedded_tag" = '__LLM_HUD_TAG__' ] && [ -n "$source_dir" ] && [ -f "$source_dir/cmd/llm-hud/VERSION" ]; then
  command -v go >/dev/null || fail "Building from source requires Go 1.25+. Release binaries do not require Go."
  (cd "$source_dir" && CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o "$exe" ./cmd/llm-hud)
else
  tag=$embedded_tag
  [ "$tag" != '__LLM_HUD_TAG__' ] || fail "Use the installer attached to a v2 release, or run ./install.sh from a checkout."
  base=${LLM_HUD_RELEASE_BASE:-"https://github.com/codermali/llm-hud/releases/download/$tag"}
  case "$base" in https://*|file://*) ;; *) fail "Use HTTPS or a local file URL" ;; esac
  curl -fsSL --retry 3 --connect-timeout 15 --max-time 180 "$base/SHA256SUMS" -o "$stage/SHA256SUMS"
  curl -fsSL --retry 3 --connect-timeout 15 --max-time 180 "$base/$asset" -o "$exe"
  expected=$(awk -v file="$asset" '$2 == file {print $1}' "$stage/SHA256SUMS")
  if command -v sha256sum >/dev/null; then hash=$(sha256sum < "$exe"); else hash=$(shasum -a 256 < "$exe"); fi
  [ -n "$expected" ] && [ "${hash%% *}" = "$expected" ] || fail "SHA256 mismatch; nothing installed."
fi
chmod 755 "$exe"
if [ "$embedded_tag" != '__LLM_HUD_TAG__' ]; then
  [ "$("$exe" --version)" = "llm-hud ${embedded_tag#v}" ] || fail "Release version mismatch."
fi
"$exe" self-install
installed="$bin_dir/llm-hud$suffix"
if [ "$binary_only" = yes ]; then
  printf 'Client settings unchanged. Preview with "%s" install --dry-run\n' "$installed"
else
  unset LLM_HUD_COMMAND_PATH
  "$installed" install --provider "$provider" || fail "Program installed. Check the results above and retry only the affected client."
fi
