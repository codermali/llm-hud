package integration

import (
	"errors"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"

	"github.com/codermali/llm-hud/v2/internal/values"
)

type obj = values.Object

type Client struct {
	ID, Command, Mode, Metrics, OnDemand, Minimum string
}

var Clients = []Client{
	{"claude", "claude", "command", "model,cwd,context,quota", "-", "1.0.71"},
	{"codex", "codex", "native", "model,cwd,five-hour-quota,weekly-quota,context", "quota-details", "0.99.0"},
	{"agy", "agy", "command", "model,cwd,context,quota", "-", ""},
	{"kiro", "kiro-cli", "native", "model,cwd,context,quota,credits", "-", "3.1.0"},
	{"kimi", "kimi", "builtin", "model,cwd,context", "quota", ""},
}

func (c Client) Executable() string {
	if v, ok := os.LookupEnv("LLM_HUD_" + strings.ToUpper(c.ID) + "_BIN"); ok {
		return v
	}
	exe, _ := exec.LookPath(c.Command)
	return exe
}
func Lookup(id string) Client {
	for _, p := range Clients {
		if p.ID == id {
			return p
		}
	}
	return Client{}
}

// Derived paths must never silently resolve against the current project.
func Home() string {
	home, _ := os.UserHomeDir()
	if runtime.GOOS == "windows" && filepath.IsAbs(os.Getenv("HOME")) {
		home = os.Getenv("HOME")
	}
	return absoluteEnv("LLM_HUD_HOME", home)
}

func absoluteEnv(key, fallback string) string {
	path := os.Getenv(key)
	if path == "" {
		path = fallback
	}
	if path == "~" || strings.HasPrefix(path, "~/") {
		base, err := os.UserHomeDir()
		if err != nil || !filepath.IsAbs(base) {
			return ""
		}
		path = filepath.Join(base, strings.TrimPrefix(path, "~"))
	}
	if !filepath.IsAbs(path) {
		return ""
	}
	return filepath.Clean(path)
}

func under(dir string, parts ...string) string {
	if dir == "" {
		return ""
	}
	return filepath.Join(append([]string{dir}, parts...)...)
}

func StateDir() string {
	return absoluteEnv("LLM_HUD_STATE_DIR", under(Home(), ".config", "llm-hud"))
}
func StylePath() string {
	return absoluteEnv("LLM_HUD_CONFIG", under(StateDir(), "config.json"))
}
func records(id, ext string) string { return under(StateDir(), "providers", id+ext) }

var errUnsafePath = errors.New("cannot resolve absolute client and recovery paths; check the home directory and path overrides")

func checkPaths(id string) error {
	if StateDir() == "" || configPath(id) == "" {
		return errUnsafePath
	}
	return nil
}
func clientID(id string) string {
	if id == "codex-footer" {
		return "codex"
	}
	return id
}
func configPath(id string) string {
	home := Home()
	switch clientID(id) {
	case "claude":
		dir := absoluteEnv("CLAUDE_CONFIG_DIR", under(home, ".claude"))
		return absoluteEnv("LLM_HUD_CLAUDE_SETTINGS", under(dir, "settings.json"))
	case "codex":
		dir := absoluteEnv("CODEX_HOME", under(home, ".codex"))
		return absoluteEnv("LLM_HUD_CODEX_CONFIG", under(dir, "config.toml"))
	case "agy":
		return absoluteEnv("LLM_HUD_AGY_SETTINGS", under(home, ".gemini", "antigravity-cli", "settings.json"))
	case "kiro":
		k := os.Getenv("KIRO_HOME")
		if !filepath.IsAbs(k) || filepath.Dir(filepath.Clean(k)) == filepath.Clean(k) || (home != "" && ancestor(k, home)) {
			k = under(home, ".kiro")
		}
		return absoluteEnv("LLM_HUD_KIRO_CONFIG", under(k, "settings", "cli.json"))
	}
	return ""
}

func ancestor(k, h string) bool {
	if real, err := filepath.EvalSymlinks(h); err == nil {
		h = real
	}
	if real, err := filepath.EvalSymlinks(k); err == nil {
		k = real
	}
	rel, e := filepath.Rel(k, h)
	return e == nil && rel != ".." && !strings.HasPrefix(rel, ".."+string(filepath.Separator))
}

func Launcher() string {
	if os.Getenv("LLM_HUD_COMMAND_PATH") != "" {
		return absoluteEnv("LLM_HUD_COMMAND_PATH", "")
	}
	exe, _ := os.Executable()
	return exe
}
