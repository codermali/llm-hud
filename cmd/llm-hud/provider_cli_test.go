package main

import (
	"context"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"

	"github.com/codermali/llm-hud/v2/internal/values"
)

// Use the test executable as an offline client, never the user's account.
func fixtureEnv(t *testing.T) string {
	t.Helper()
	root := testEnv(t)
	for _, name := range []string{"CLAUDE", "CODEX", "AGY", "KIRO", "KIMI"} {
		t.Setenv("LLM_HUD_"+name+"_BIN", os.Args[0])
	}
	t.Setenv("LLM_HUD_TEST_SCENARIO", "ok")
	// Race builds normally sleep for a second on each helper exit.
	t.Setenv("GORACE", strings.TrimSpace(os.Getenv("GORACE")+" atexit_sleep_ms=10"))
	return root
}

func TestQuotaDoctorCountsWithoutLeakingBalances(t *testing.T) {
	root := fixtureEnv(t)
	for _, id := range []string{"codex", "agy"} {
		cli(t, "", 0, "install", "--provider", id)
	}
	for _, tc := range []struct {
		id, mode string
		want     int
	}{
		{"codex", "weekly-only", 1}, {"codex", "multi", 3}, {"codex", "no-quota", 0},
		{"codex", "login-error", 0}, {"codex", "quota-failure", 0},
		{"agy", "ok", 3}, {"agy", "malformed", 0}, {"agy", "quota-failure", 0},
	} {
		t.Run(tc.id+"/"+tc.mode, func(t *testing.T) {
			t.Setenv("LLM_HUD_TEST_SCENARIO", tc.mode)
			status, want := 0, "ok"
			if tc.want == 0 {
				status, want = 1, "fail"
			}
			raw := cli(t, "", status, "doctor", "--provider", tc.id, "--quota", "--json")
			if strings.Contains(raw, root) || strings.Contains(raw, "private-fixture") || strings.Contains(raw, "usedPercent") || strings.Contains(raw, "remaining_") {
				t.Fatalf("unredacted diagnostics: %q", raw)
			}
			doc, e := values.Decode([]byte(raw))
			if e != nil {
				t.Fatal(e)
			}
			if doc["live"] != true || doc["quota"] != true || doc["healthy"] != (tc.want > 0) {
				t.Fatal(raw)
			}
			p := values.Map(values.List(doc["providers"])[0])
			checked := false
			for _, v := range values.List(p["checks"]) {
				c := values.Map(v)
				if len(c) != 2 {
					t.Fatal("expected only status and id", c)
				}
				if c["id"] == "quota" {
					checked = true
					if c["status"] != want {
						t.Fatal(raw)
					}
				}
			}
			if !checked {
				t.Fatal("missing quota check", raw)
			}
			if tc.want > 0 {
				human := cli(t, "", 0, "doctor", "--provider", tc.id, "--quota")
				if !strings.Contains(human, fmt.Sprintf("%d readable quota window", tc.want)) || strings.Contains(human, "private-fixture") || strings.Contains(human, "%") {
					t.Fatal(human)
				}
			}
		})
	}
}

func TestOfflineClientsAndDiagnosticExitCodes(t *testing.T) {
	fixtureEnv(t)
	if out := cli(t, "", 0, "providers"); !strings.Contains(out, "kimi\tdetected\tbuiltin") || !strings.Contains(out, "codex\tdetected\tnative") {
		t.Fatal(out)
	}
	dry := cli(t, "", 0, "install", "--dry-run")
	if strings.Count(dry, "[planned]") != 4 || !strings.Contains(dry, "[builtin] kimi") {
		t.Fatal(dry)
	}
	cli(t, "", 0, "install")
	if out := cli(t, "", 0, "doctor", "--live"); !strings.Contains(out, "[ok] Kiro") || !strings.Contains(out, "[ok] Kimi") {
		t.Fatal(out)
	}
	for id, scenario := range map[string]string{"kimi": "bad-toolbar", "kiro": "disabled-lite"} {
		t.Setenv("LLM_HUD_TEST_SCENARIO", scenario)
		if out := cli(t, "", 1, "doctor", "--live", "--provider", id); !strings.Contains(out, "[fail]") {
			t.Fatal(out)
		}
	}
	t.Setenv("LLM_HUD_TEST_SCENARIO", "ok")
	if out := cli(t, "", 2, "doctor", "--provider", "kiro", "--quota", "--json"); !strings.Contains(out, "unsupported_quota") {
		t.Fatal(out)
	}
	t.Setenv("LLM_HUD_AGY_BIN", "")
	t.Setenv("LLM_HUD_CODEX_BIN", "")
	if out := cli(t, "", 1, "doctor", "--quota", "--json"); !strings.Contains(out, "no_quota_target") || !strings.Contains(out, "missing_cli") {
		t.Fatal(out)
	}
	if out := cli(t, "", 1, "doctor", "--provider", "codex", "--live", "--json"); !strings.Contains(out, "no_live_target") {
		t.Fatal(out)
	}
	cli(t, "", 0, "uninstall")
	for _, field := range []string{"CLAUDE", "KIRO", "KIMI"} {
		t.Setenv("LLM_HUD_"+field+"_BIN", "")
	}
	if out := cli(t, "", 1, "install"); !strings.Contains(out, "No supported") {
		t.Fatal(out)
	}
}

func TestFooterProbeAndSeparateRecovery(t *testing.T) {
	root := fixtureEnv(t)
	name := "llm-hud"
	if runtime.GOOS == "windows" {
		name += ".exe"
	}
	path := filepath.Join(root, name)
	put(t, path, []byte("fixture"), 0755)
	t.Setenv("LLM_HUD_COMMAND_PATH", path)
	config := filepath.Join(root, "config.toml")
	initial := []byte("model = \"private-fixture\"\n")
	put(t, config, initial, 0600)
	t.Setenv("LLM_HUD_TEST_SCENARIO", "refuse-footer")
	if out := cli(t, "", 1, "codex-footer", "enable"); !strings.Contains(out, "did not accept") {
		t.Fatal(out)
	}
	expectContents(t, config, initial)
	t.Setenv("LLM_HUD_TEST_SCENARIO", "probe-footer")
	cli(t, "", 0, "install", "--provider", "codex")
	cli(t, "", 0, "codex-footer", "enable")
	if out := cli(t, "", 0, "codex-footer", "status"); !strings.Contains(out, "LLM HUD MCP") || !strings.Contains(out, "restore available") {
		t.Fatal(out)
	}
	if out := cli(t, "", 0, "uninstall", "--provider", "codex"); !strings.Contains(out, "codex-footer restore") {
		t.Fatal(out)
	}
	raw := cli(t, "", 0, "doctor", "--provider", "codex", "--json")
	var report struct {
		Providers []struct {
			Recovery []string `json:"recovery"`
			Native   bool     `json:"native_configured"`
			User     string   `json:"user_selection"`
			Session  bool     `json:"session_verified"`
		}
	}
	if e := json.Unmarshal([]byte(raw), &report); e != nil || len(report.Providers) != 1 {
		t.Fatal(raw)
	}
	p := report.Providers[0]
	if len(p.Recovery) != 1 || p.Recovery[0] != "codex-footer" || p.Native || p.Session || p.User != "llm-hud-mcp" {
		t.Fatal(p)
	}
	t.Setenv("LLM_HUD_CODEX_BIN", "")
	cli(t, "", 1, "codex-footer", "native")
	cli(t, "", 0, "codex-footer", "restore")
	expectContents(t, config, initial)
}

func TestAccountStreamErrorsAndInterrupt(t *testing.T) {
	fixtureEnv(t)
	for _, tc := range []struct {
		mode     string
		status   int
		contains string
	}{
		{"weekly-only", 0, "7d "}, {"noise", 0, "45% used"}, {"multi", 0, "primary "},
		{"closed", 1, "stopped responding"}, {"no-quota", 1, "no readable quota"},
		{"quota-failure", 1, "rejected"}, {"login-error", 1, "rejected"},
	} {
		t.Setenv("LLM_HUD_TEST_SCENARIO", tc.mode)
		out := cli(t, "", tc.status, "watch", "codex", "--once")
		if !strings.Contains(out, tc.contains) || strings.Contains(out, "private-fixture") || tc.mode == "weekly-only" && strings.Contains(out, "5h ") {
			t.Fatalf("%s: %s", tc.mode, out)
		}
	}
	t.Setenv("LLM_HUD_CODEX_BIN", "")
	cli(t, "", 1, "watch", "codex", "--once")
	t.Setenv("LLM_HUD_TEST_CHILD", "1")
	t.Setenv("LLM_HUD_TEST_SCENARIO", "pending")
	waiting := filepath.Join(t.TempDir(), "waiting")
	t.Setenv("LLM_HUD_TEST_WAITING", waiting)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	server, err := startServer(ctx, os.Args[0])
	if err != nil {
		t.Fatal(err)
	}
	defer server.close()
	for range 2 {
		groups, err := server.read()
		if err != nil || len(groups) != 1 || groups[0].Windows[0].Value != 45 {
			t.Fatalf("%v %v", groups, err)
		}
	}
	done := make(chan error, 1)
	go func() { _, err := server.read(); done <- err }()
	deadline := time.Now().Add(5 * time.Second)
	for {
		if _, err := os.Stat(waiting); err == nil {
			break
		}
		if time.Now().After(deadline) {
			t.Fatal("fixture did not receive third request")
		}
		time.Sleep(10 * time.Millisecond)
	}
	cancel()
	select {
	case err := <-done:
		if err == nil {
			t.Fatal("read after cancellation succeeded")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("cancellation did not stop server")
	}
}

func TestCLISelectionAndInvalidArguments(t *testing.T) {
	testEnv(t)
	for _, args := range [][]string{
		{}, {"invalid"}, {"render", "codex"}, {"mcp", "agy"}, {"watch", "codex", "--interval", "0"},
		{"preview", "nonexistent"}, {"preview", "agy", "--provider", "claude"}, {"preview", "--width", "-1"},
		{"codex-footer", "bad"}, {"doctor", "--provider", "unknown"}, {"providers", "abc"}, {"install", "a", "b"},
	} {
		if _, e := parse(args); e == nil {
			t.Fatalf("accepted %v", args)
		}
	}
	for _, name := range []string{"--help", "help", "-h"} {
		if out := cli(t, "", 0, name); !strings.Contains(out, "--dry-run") {
			t.Fatal(out)
		}
	}
	if out := cli(t, "", 0, "doctor", "--help"); !strings.Contains(out, "--quota") {
		t.Fatal(out)
	}
	if out := cli(t, "", 0, "preview", "--provider", "agy", "--width", "70", "--no-color"); strings.Contains(out, "Claude") || !strings.Contains(out, "Antigravity") {
		t.Fatal(out)
	}
}
