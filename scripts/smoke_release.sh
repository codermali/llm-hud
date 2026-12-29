#!/bin/sh
# Install exactly the assets we will publish, using local file URLs.
set -eu
dir=$(CDPATH= cd -- "$1" && pwd -P)
home=$(mktemp -d)
trap 'rm -rf -- "$home"' EXIT
unset LLM_HUD_LOCAL_BINARY LLM_HUD_CONFIG LLM_HUD_HOME LLM_HUD_BIN_DIR LLM_HUD_INSTALL_DIR LLM_HUD_COMMAND_PATH
unset LLM_HUD_STATE_DIR LLM_HUD_CLAUDE_SETTINGS LLM_HUD_AGY_SETTINGS LLM_HUD_KIRO_CONFIG LLM_HUD_CODEX_CONFIG
unset KIRO_HOME CLAUDE_CONFIG_DIR CODEX_HOME
export HOME="$home" USERPROFILE="$home"
suffix=
case "$(uname -s)" in
  MINGW*|MSYS*|CYGWIN*)
    suffix=.exe
    dir=$(cygpath -m "$dir")
    USERPROFILE=$(cygpath -w "$home")
    export USERPROFILE LLM_HUD_HOME="$USERPROFILE"
    base="file:///$dir"
    ;;
  *) base="file://$dir" ;;
esac
export LLM_HUD_RELEASE_BASE="$base"
export LLM_HUD_CLAUDE_BIN=true LLM_HUD_AGY_BIN=true LLM_HUD_KIRO_BIN=true LLM_HUD_CODEX_BIN=true LLM_HUD_KIMI_BIN=
client="$home/.local/bin/llm-hud$suffix"
sh "$dir/install.sh" --binary-only
[ ! -e "$home/.config/llm-hud" ]
"$client" --version
"$client" preview --columns 88 --no-color
"$client" install --dry-run
[ ! -e "$home/.config/llm-hud" ]
sh "$dir/install.sh"
"$client" install
"$client" uninstall
[ ! -e "$home/.config/llm-hud/providers/claude.json" ]
