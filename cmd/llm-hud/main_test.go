package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/codermali/llm-hud/v2/internal/hud"
	"github.com/codermali/llm-hud/v2/internal/values"
)

func TestMain(m *testing.M) {
	if os.Getenv("LLM_HUD_TEST_CHILD") == "1" {
		if len(os.Args) == 2 && os.Args[1] == "delegate-sleeper" {
			marker := os.Getenv("LLM_HUD_TEST_MARKER")
			if marker == "" || os.WriteFile(marker+".started", nil, 0600) != nil {
				os.Exit(1)
			}
			time.Sleep(1200 * time.Millisecond)
			if os.WriteFile(marker+".finished", nil, 0600) != nil {
				os.Exit(1)
			}
			os.Exit(0)
		}
		if code, handled := clientFixture(os.Args[1:]); handled {
			os.Exit(code)
		}
		if fixture := os.Getenv("LLM_HUD_TEST_HELP"); fixture != "" && len(os.Args) > 1 {
			if os.Args[1] == "--version" {
				fmt.Fprintln(os.Stderr, "private-client 2.4.1 marker-secret")
				if fixture == "version-fail" {
					os.Exit(19)
				}
				os.Exit(0)
			}
			if os.Args[len(os.Args)-1] == "--help" {
				switch fixture {
				case "failed":
					fmt.Fprintln(os.Stderr, "marker-secret")
					os.Exit(42)
				case "missing":
					fmt.Println("usage: other switches")
				case "overflow":
					fmt.Println(strings.Repeat("x", 9<<20))
				}
				os.Exit(0)
			}
		}
		os.Exit(run(os.Args[1:]))
	}
	os.Exit(m.Run())
}
func cli(t *testing.T, data string, status int, args ...string) string {
	t.Helper()
	cmd := exec.Command(os.Args[0], args...)
	cmd.Env = append(os.Environ(), "LLM_HUD_TEST_CHILD=1")
	cmd.Stdin = strings.NewReader(data)
	b, e := cmd.CombinedOutput()
	if cmd.ProcessState == nil || cmd.ProcessState.ExitCode() != status {
		t.Fatalf("%s: %s (%v)", args, b, e)
	}
	return string(b)
}
func testEnv(t *testing.T) string {
	t.Helper()
	dir := t.TempDir()
	// Each child sees only synthetic clients and isolated configuration.
	for _, key := range []string{"LLM_HUD_TEST_HELP", "LLM_HUD_TEST_SCENARIO", "LLM_HUD_COMMAND_PATH", "LLM_HUD_DELEGATING", "LLM_HUD_CONFIG", "CLAUDE_CONFIG_DIR", "CODEX_HOME", "KIRO_HOME", "NO_COLOR"} {
		t.Setenv(key, "")
	}
	t.Setenv("HOME", dir)
	t.Setenv("USERPROFILE", dir)
	t.Setenv("LLM_HUD_BIN_DIR", filepath.Join(dir, "bin"))
	t.Setenv("LLM_HUD_INSTALL_DIR", filepath.Join(dir, "runtime"))
	t.Setenv("LLM_HUD_AGY_SETTINGS", filepath.Join(dir, "agy.json"))
	t.Setenv("LLM_HUD_KIRO_CONFIG", filepath.Join(dir, "kiro.json"))
	t.Setenv("LLM_HUD_AGY_BIN", "")
	t.Setenv("LLM_HUD_KIRO_BIN", "")
	t.Setenv("LLM_HUD_KIMI_BIN", "")
	t.Setenv("LLM_HUD_HOME", dir)
	t.Setenv("LLM_HUD_STATE_DIR", filepath.Join(dir, "state"))
	t.Setenv("LLM_HUD_CLAUDE_BIN", os.Args[0])
	t.Setenv("LLM_HUD_CODEX_BIN", os.Args[0])
	t.Setenv("LLM_HUD_CLAUDE_SETTINGS", filepath.Join(dir, "claude.json"))
	t.Setenv("LLM_HUD_CODEX_CONFIG", filepath.Join(dir, "config.toml"))
	t.Setenv("LLM_HUD_COMMAND_PATH", os.Args[0])
	return dir
}
func TestCLI(t *testing.T) {
	dir := testEnv(t)
	if got := cli(t, "", 0, "--version"); got != "llm-hud "+version+"\n" {
		t.Fatal(got)
	}
	cli(t, "", 2, "uninstall", "--forget")
	cli(t, "", 2, "watch", "codex", "--interval", "NaN")
	cli(t, "", 2, "preview", "--columns", "0")
	cli(t, "", 2, "install", "--provider", "")
	cli(t, "", 2, "install", "--dryrun")
	cli(t, "", 0, "install", "--provider", "claude", "--dry-run")
	if out := cli(t, "", 0, "preview", "--no-color", "--columns", "88"); !strings.Contains(out, "24% used") || strings.Contains(out, "\x1b") {
		t.Fatal(out)
	}
	files, _ := os.ReadDir(dir)
	if len(files) > 0 {
		t.Fatal("preview created files")
	}
}
func TestDoctorPrivateAndLive(t *testing.T) {
	dir := testEnv(t)
	cli(t, "", 0, "install", "--provider", "claude")
	got := cli(t, "", 0, "doctor", "--live", "--json", "--provider", "claude")
	if strings.Contains(got, dir) || !strings.Contains(got, `"id":"render"`) {
		t.Fatal(got)
	}
	t.Setenv("LLM_HUD_CONFIG", filepath.Join(dir, "secret.json"))
	invalid := cli(t, "", 1, "doctor", "--json", "--provider", "claude")
	if strings.Contains(invalid, "secret") || !strings.Contains(invalid, "invalid_display_config") {
		t.Fatal(invalid)
	}
	got = cli(t, `{"context_window":{"used_percentage":18}}`, 0, "render", "claude", "--no-color")
	if !strings.Contains(got, "82% left") {
		t.Fatal(got)
	}
}
func TestWatchStdio(t *testing.T) {
	testEnv(t)
	out := cli(t, "", 0, "watch", "codex", "--once")
	if !strings.Contains(out, "45% used") || strings.Contains(out, "\x1b") {
		t.Fatal(out)
	}
}
func TestMCPFramingAndThreadIsolation(t *testing.T) {
	testEnv(t)
	var in, out bytes.Buffer
	in.WriteString(strings.Repeat("X", maxLine+1) + "\n")
	in.WriteString("not-json\n")
	in.WriteString(`{"jsonrpc":"2.0","method":"notifications/initialized"}` + "\n")
	enc := json.NewEncoder(&in)
	for n, model := range []string{"First", "Second"} {
		state := obj{"thread": obj{"name": "secret", "model": obj{"display_name": model}}}
		_ = enc.Encode(obj{"jsonrpc": "2.0", "id": n, "method": "resources/read", "params": obj{"uri": resourceURI, "_meta": obj{stateKey: state}}})
	}
	if e := serve(&in, &out); e != nil {
		t.Fatal(e)
	}
	lines := strings.Split(strings.TrimSpace(out.String()), "\n")
	if len(lines) != 4 || !strings.Contains(lines[0], "-32700") || !strings.Contains(lines[2], "First") || !strings.Contains(lines[3], "Second") || strings.Contains(lines[3], "First") || strings.Contains(out.String(), "secret") {
		t.Fatal(out.String())
	}
}
func TestMCPErrors(t *testing.T) {
	testEnv(t)
	for _, test := range []struct {
		input string
		code  int
	}{
		{`{"id":1,"method":"ping"}`, -32600},
		{`{"jsonrpc":"2.0","id":"x","method":"bogus"}`, -32601},
		{`{"jsonrpc":"2.0","id":1,"method":"resources/read","params":{"uri":"other"}}`, -32602},
	} {
		var out bytes.Buffer
		if e := serve(strings.NewReader(test.input), &out); e != nil {
			t.Fatal(e)
		}
		if !strings.Contains(out.String(), fmt.Sprint(test.code)) {
			t.Fatal(out.String())
		}
	}
}
func TestObservationCache(t *testing.T) {
	testEnv(t)
	start := time.Unix(1800000000, 0)
	for i, n := range []float64{24, 32, 24} {
		s := hud.Snapshot{Windows: []hud.Window{{Label: "5h", Value: n}}}
		observe(&s, start.Add(time.Duration(i)*time.Minute))
		if i == 2 && s.Windows[0].Age != 2*time.Minute {
			t.Fatal(s.Windows)
		}
	}
}
func TestReplayNeverInvokesPreviousScript(t *testing.T) {
	dir := testEnv(t)
	path := filepath.Join(dir, "claude.json")
	if e := os.WriteFile(path, []byte(`{"statusLine":{"type":"command","command":"echo marker-previous"}}`), 0600); e != nil {
		t.Fatal(e)
	}
	dry := cli(t, "", 0, "install", "--provider", "claude", "--dry-run")
	if strings.Contains(dry, "marker-previous") || !strings.Contains(dry, "session input") {
		t.Fatal(dry)
	}
	cli(t, "", 0, "install", "--provider", "claude")
	t.Setenv("LLM_HUD_DELEGATING", "1")
	if strings.Contains(cli(t, "{}", 0, "render", "claude"), "marker-previous") {
		t.Fatal("recursive delegation")
	}
}
func FuzzMCP(f *testing.F) {
	for _, sample := range []string{`{}`, `{"jsonrpc":"2.0","id":1,"method":"ping"}`, `{"jsonrpc":"2.0","method":"tools/call","params":{}}`} {
		f.Add(sample)
	}
	f.Fuzz(func(t *testing.T, data string) {
		if len(data) > 32768 {
			t.Skip()
		}
		m, e := values.Decode([]byte(data))
		if e == nil {
			_ = json.NewEncoder(io.Discard).Encode(reply(m))
		}
	})
}
