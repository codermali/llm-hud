package main

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/codermali/llm-hud/v2/internal/values"
)

func TestHelpFailureIsNotAnUnsupportedCapability(t *testing.T) {
	testEnv(t)
	t.Setenv("LLM_HUD_KIMI_BIN", os.Args[0])
	cli(t, "", 0, "install", "--provider", "codex")
	for _, id := range []string{"kimi", "codex"} {
		for _, fixture := range []string{"missing", "failed", "empty", "overflow", "version-fail"} {
			t.Setenv("LLM_HUD_TEST_HELP", fixture)
			rc, expected := 1, "fail"
			if fixture == "missing" {
				rc, expected = 0, "skip"
			}
			out := cli(t, "", rc, "doctor", "--provider", id, "--live", "--json")
			if strings.Contains(out, "private-client") || strings.Contains(out, "marker-secret") {
				t.Fatal("private text leaked")
			}
			doc, e := values.Decode([]byte(out))
			if e != nil {
				t.Fatal(e)
			}
			report := values.Map(values.List(doc["providers"])[0])
			if fixture == "version-fail" {
				if report["version"] != nil || !strings.Contains(out, "version_probe_failed") {
					t.Fatal(out)
				}
				continue
			}
			if report["version"] != "2.4.1" || values.Map(values.List(report["checks"])[0])["status"] != expected {
				t.Fatal(out)
			}
		}
	}
}

func TestNoHomeRenderDoesNotReadOrCreateLocalState(t *testing.T) {
	root := t.TempDir()
	t.Chdir(root)
	for _, key := range []string{"HOME", "USERPROFILE", "LLM_HUD_HOME", "LLM_HUD_CONFIG", "LLM_HUD_STATE_DIR", "CLAUDE_CONFIG_DIR", "LLM_HUD_CLAUDE_SETTINGS"} {
		t.Setenv(key, "")
	}
	state := filepath.Join(root, ".config", "llm-hud")
	if e := os.MkdirAll(state, 0700); e != nil {
		t.Fatal(e)
	}
	if e := os.WriteFile(filepath.Join(state, "config.json"), []byte(`{"header":["model"]}`), 0600); e != nil {
		t.Fatal(e)
	}
	out := cli(t, `{"rate_limits":{"five_hour":{"used_percentage":20}}}`, 0, "render", "claude", "--no-color")
	if !strings.Contains(out, "Claude") || !strings.Contains(out, "20% used") {
		t.Fatal(out)
	}
	if entries, e := os.ReadDir(state); e != nil || len(entries) != 1 {
		t.Fatal("render changed project state", entries, e)
	}
}
