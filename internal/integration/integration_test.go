package integration

import (
	"bytes"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/codermali/llm-hud/v2/internal/store"
	"github.com/codermali/llm-hud/v2/internal/values"
)

func sandbox(t *testing.T) string {
	t.Helper()
	home := t.TempDir()
	for _, v := range []string{"LLM_HUD_CLAUDE_SETTINGS", "LLM_HUD_CODEX_CONFIG", "LLM_HUD_AGY_SETTINGS", "LLM_HUD_KIRO_CONFIG", "LLM_HUD_STATE_DIR", "CODEX_HOME", "KIRO_HOME", "CLAUDE_CONFIG_DIR"} {
		t.Setenv(v, "")
	}
	t.Setenv("LLM_HUD_HOME", home)
	path := filepath.Join(home, "llm-hud.exe")
	if e := os.WriteFile(path, []byte("test"), 0755); e != nil {
		t.Fatal(e)
	}
	t.Setenv("LLM_HUD_COMMAND_PATH", path)
	return home
}
func write(t *testing.T, path, data string) {
	t.Helper()
	if e := os.MkdirAll(filepath.Dir(path), 0700); e != nil {
		t.Fatal(e)
	}
	if e := os.WriteFile(path, []byte(data), 0600); e != nil {
		t.Fatal(e)
	}
}
func read(t *testing.T, path string) string {
	t.Helper()
	b, e := os.ReadFile(path)
	if e != nil {
		t.Fatal(e)
	}
	return string(b)
}
func apply(t *testing.T, id, action string, dry bool) Result {
	t.Helper()
	r, e := Apply(id, action, dry)
	if e != nil {
		t.Fatalf("%s %s: %s", id, action, e)
	}
	return r
}

func TestDryRunAndStableReinstall(t *testing.T) {
	for _, id := range []string{"claude", "agy", "codex", "kiro"} {
		t.Run(id, func(t *testing.T) {
			sandbox(t)
			if r := apply(t, id, "install", true); r.Status != "planned" {
				t.Fatal(r)
			}
			for _, path := range []string{StateDir(), configPath(id)} {
				if _, e := os.Stat(path); !os.IsNotExist(e) {
					t.Fatal("dry run wrote", path)
				}
			}
			apply(t, id, "install", false)
			if !Inspect(id).Configured {
				t.Fatal(Inspect(id))
			}
			for _, path := range []string{configPath(id), records(id, ".json")} {
				f, e := os.Stat(path)
				if e != nil {
					t.Fatal(e)
				}
				if r := apply(t, id, "install", false); r.Status != "unchanged" {
					t.Fatal(r)
				}
				now, e := os.Stat(path)
				if e != nil || !os.SameFile(f, now) || !now.ModTime().Equal(f.ModTime()) {
					t.Error("unexpected rewrite", path)
				}
			}
			apply(t, id, "uninstall", false)
			if HasRecords(id) {
				t.Error("left recovery state")
			}
		})
	}
}
func TestConservativeTOML(t *testing.T) {
	for _, sample := range []string{
		"[tui]\nstatus_line=[\"git-branch\"]\n",
		"tui.'status_line' = [\n 'git-branch', # note\n]\n",
		"# test\r\n[\"tui\"]\r\n\"status_line\" = [\"git-branch\"]\r\n",
		"example = '''\n[tui]\nstatus_line = ['wrong']\n'''\n[tui]\nstatus_line=['git-branch']\n",
		"tui.unrelated = nan\n",
	} {
		sandbox(t)
		path := configPath("codex")
		write(t, path, sample)
		apply(t, "codex", "install", false)
		if !Inspect("codex").Configured {
			t.Fatal(Inspect("codex"))
		}
		apply(t, "codex", "uninstall", false)
		orig, _ := parseTOML([]byte(sample))
		got, err := parseTOML([]byte(read(t, path)))
		if err != nil || !sameValue(orig, got) {
			t.Errorf("roundtrip failed: %s %v", sample, got)
		}
	}
}
func TestPreserveFormattingAndExternalChanges(t *testing.T) {
	sandbox(t)
	path := configPath("codex")
	write(t, path, "[tui]\nstatus_line = [\"git-branch\"]\n")
	apply(t, "codex", "install", false)
	decorated := strings.Replace(read(t, path), `"model-with-reasoning",`, "\"model-with-reasoning\", # local note\n", 1)
	write(t, path, decorated)
	apply(t, "codex", "install", false)
	if read(t, path) != decorated {
		t.Fatal("lost comment")
	}
	write(t, path, "[tui]\nstatus_line = [\"external\"]\n")
	for _, action := range []string{"install", "uninstall"} {
		if _, err := Apply("codex", action, false); err == nil {
			t.Fatal("expected conflict")
		}
	}
	if !HasRecords("codex") {
		t.Fatal("discarded backup")
	}
}
func TestKiroKeepsAddedSettings(t *testing.T) {
	sandbox(t)
	write(t, configPath("kiro"), `{"chat.statusLine.lite":{"usage":false}}`)
	apply(t, "kiro", "install", false)
	raw := strings.Replace(read(t, configPath("kiro")), `"usage": true`, `"date": true,"usage":true`, 1)
	write(t, configPath("kiro"), raw)
	apply(t, "kiro", "uninstall", false)
	cfg, _ := values.Decode([]byte(read(t, configPath("kiro"))))
	if !sameValue(cfg, obj{"chat.statusLine.lite": obj{"date": true, "usage": false}}) {
		t.Fatal(cfg)
	}
}
func TestInvalidInputsNeverOverwrite(t *testing.T) {
	sandbox(t)
	for id, raw := range map[string]string{"claude": `{"nested":{"n":1,"n":2}}`, "kiro": `{"chat.statusLine.tui":{"usage":12}}`, "codex": "tui = {status_line=['git-branch']}\n", "agy": "invalid"} {
		path := configPath(id)
		write(t, path, raw)
		for _, dry := range []bool{true, false} {
			if _, e := Apply(id, "install", dry); e == nil {
				t.Errorf("%s: expected error", id)
			}
		}
		if HasRecords(id) || read(t, path) != raw {
			t.Fatal("unsafe changes")
		}
	}
}
func TestRecoveryAndFutureState(t *testing.T) {
	sandbox(t)
	for _, id := range []string{"claude", "codex", "kiro", "agy"} {
		apply(t, id, "install", false)
		state, journal := records(id, ".json"), records(id, ".journal.json")
		data := read(t, state)
		write(t, journal, `{"schema":1,"op":"install","previous_state":null,"pending_state":`+data+"}")
		if _, e := Apply(id, "install", true); e == nil {
			t.Fatal("pending journal ignored")
		}
		if err := os.Remove(state); err != nil {
			t.Fatal(err)
		}
		apply(t, id, "install", false)
		if read(t, state) != data {
			t.Fatal("recovery failed")
		}
		write(t, state, `{"schema":99}`)
		if _, e := Apply(id, "uninstall", false); e == nil {
			t.Fatal("future state accepted")
		}
		if read(t, state) != `{"schema":99}` {
			t.Fatal("future state changed")
		}
	}
}
func TestCodexFooterIndependent(t *testing.T) {
	sandbox(t)
	path := configPath("codex")
	before := `[tui]
status_line=["git-branch"]
status_line_provider={server="old",tool="custom"}
`
	write(t, path, before)
	apply(t, "codex", "install", false)
	apply(t, "codex-footer", "enable", false)
	if s := Inspect("codex"); !s.Native || !s.Configured || s.Selection != "llm-hud-mcp" || len(s.Recovery) != 2 {
		t.Fatal(s)
	}
	apply(t, "codex", "uninstall", false)
	if s := Inspect("codex"); s.Native || !s.Configured || !slices.Equal(s.Recovery, []string{"codex-footer"}) {
		t.Fatal(s)
	}
	apply(t, "codex-footer", "native", false)
	apply(t, "codex-footer", "restore", false)
	initial, _ := parseTOML([]byte(before))
	final, _ := parseTOML([]byte(read(t, path)))
	if !sameValue(initial, final) {
		t.Fatalf("%v != %v", initial, final)
	}
}
func TestManualRegistrationNeverRemoved(t *testing.T) {
	sandbox(t)
	b, _ := editTOML(nil, "mcp_servers", "llm-hud", obj{"command": Launcher(), "args": []any{"mcp", "codex"}})
	write(t, configPath("codex"), string(b))
	apply(t, "codex-footer", "enable", false)
	apply(t, "codex-footer", "restore", false)
	if !bytes.Equal([]byte(read(t, configPath("codex"))), b) {
		t.Fatal("manual server lost")
	}
}
func TestExternalEditBetweenPlanAndCommit(t *testing.T) {
	sandbox(t)
	o, err := load("claude", false)
	if err != nil {
		t.Fatal(err)
	}
	p, err := o.prepare("install")
	if err != nil {
		t.Fatal(err)
	}
	write(t, o.config.Path, "{}")
	tx, err := o.preflight(p)
	if err != nil {
		t.Fatal(err)
	}
	if e := o.commit(tx); e != store.ErrChanged {
		t.Fatalf("expected conflict, got %v", e)
	}
	if read(t, o.config.Path) != "{}" || HasRecords("claude") {
		t.Fatal("changed external settings")
	}
}
