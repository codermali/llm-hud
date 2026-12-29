package integration

import (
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

func Home() string {
	h, _ := os.UserHomeDir()
	if runtime.GOOS == "windows" && os.Getenv("HOME") != "" {
		if v := os.Getenv("HOME"); filepath.IsAbs(v) {
			h = v
		}
	}
	return envPath("LLM_HUD_HOME", h)
}
func envPath(key, fallback string) string {
	v := os.Getenv(key)
	if v == "" {
		return fallback
	}
	if v == "~" || strings.HasPrefix(v, "~/") {
		h, _ := os.UserHomeDir()
		return filepath.Join(h, strings.TrimPrefix(v, "~"))
	}
	return filepath.Clean(v)
}
func StateDir() string {
	return envPath("LLM_HUD_STATE_DIR", filepath.Join(Home(), ".config", "llm-hud"))
}
func StylePath() string             { return envPath("LLM_HUD_CONFIG", filepath.Join(StateDir(), "config.json")) }
func records(id, ext string) string { return filepath.Join(StateDir(), "providers", id+ext) }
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
		return envPath("LLM_HUD_CLAUDE_SETTINGS", filepath.Join(envPath("CLAUDE_CONFIG_DIR", filepath.Join(home, ".claude")), "settings.json"))
	case "codex":
		return envPath("LLM_HUD_CODEX_CONFIG", filepath.Join(envPath("CODEX_HOME", filepath.Join(home, ".codex")), "config.toml"))
	case "agy":
		return envPath("LLM_HUD_AGY_SETTINGS", filepath.Join(home, ".gemini", "antigravity-cli", "settings.json"))
	case "kiro":
		k := os.Getenv("KIRO_HOME")
		if !filepath.IsAbs(k) || ancestor(k, home) {
			k = filepath.Join(home, ".kiro")
		}
		return envPath("LLM_HUD_KIRO_CONFIG", filepath.Join(k, "settings", "cli.json"))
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
	if cmd := envPath("LLM_HUD_COMMAND_PATH", ""); cmd != "" {
		return cmd
	}
	exe, _ := os.Executable()
	return exe
}
