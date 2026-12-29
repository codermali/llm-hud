#!/bin/sh
set -eu
cd "$(dirname -- "$0")/.."
version=$(cat cmd/llm-hud/VERSION)
tag="v$version"
[ -z "${GITHUB_REF_NAME:-}" ] || [ "$GITHUB_REF_NAME" = "$tag" ] || { echo 'Tag and version differ' >&2; exit 1; }
out=${1:-"build/release/$tag"}
mkdir -p "$out"
for os in darwin linux windows; do
  for arch in amd64 arm64; do
    name="llm-hud-$os-$arch"
    if [ "$os" = windows ]; then name="$name.exe"; fi
    CGO_ENABLED=0 GOOS="$os" GOARCH="$arch" go build -trimpath -buildvcs=false -ldflags="-s -w" -o "$out/$name" ./cmd/llm-hud
  done
done
sed "s/^embedded_tag='__LLM_HUD_TAG__'$/embedded_tag='$tag'/" install.sh > "$out/install.sh"
chmod +x "$out/install.sh"
# Include all licenses used by the statically linked release binaries.
go list -m -f '{{if not .Main}}{{.Path}} {{.Dir}}{{end}}' all > "$out/modules.txt"
{
  cat LICENSE
  printf '\nGo runtime and standard library\n'
  cat "$(go env GOROOT)/LICENSE"
  while read -r module module_dir; do
    [ -n "$module" ] || continue
    printf '\n%s\n' "$module"
    if [ -f "$module_dir/LICENSE" ]; then cat "$module_dir/LICENSE"; else cat "$module_dir/LICENSE.txt"; fi
  done < "$out/modules.txt"
} > "$out/NOTICE.txt"
rm "$out/modules.txt"
cd "$out"
set -- install.sh NOTICE.txt llm-hud-darwin-amd64 llm-hud-darwin-arm64 llm-hud-linux-amd64 llm-hud-linux-arm64 llm-hud-windows-amd64.exe llm-hud-windows-arm64.exe
if command -v sha256sum >/dev/null; then sha256sum "$@" > SHA256SUMS; else shasum -a 256 "$@" > SHA256SUMS; fi
