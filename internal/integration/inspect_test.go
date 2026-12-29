package integration

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/codermali/llm-hud/v2/internal/store"
	"github.com/codermali/llm-hud/v2/internal/values"
)

func TestResolveRendererInsteadOfMatchingSuffix(t *testing.T) {
	for _, cmd := range []string{`echo llm-hud render claude`, `printf 'llm-hud render claude'`, `echo llm-hud render agy`, `/usr/bin/my-llm-hud render agy`, `'/unclosed/llm-hud render agy`} {
		if isHUDCommand(cmd) {
			t.Error("false positive", cmd)
		}
	}
	for _, cmd := range []string{`llm-hud render claude`, `'/tools/my dir/llm-hud' render --no-color claude`, `NO_COLOR=1 llm-hud render agy`, `python3 -m llm_hud render claude --no-color`, `call "C:\Program Files\llm-hud.exe" render agy`, `'/some/dir'"'"'s/llm-hud' render claude`} {
		if !isHUDCommand(cmd) {
			t.Error("not recognized", cmd)
		}
	}
	sandbox(t)
	write(t, configPath("claude"), `{"statusLine":{"type":"command","command":"echo llm-hud render claude"}}`)
	r := apply(t, "claude", "install", true)
	if !strings.Contains(r.Message, "will also receive") {
		t.Fatal(r)
	}
}
func TestValidateEveryLauncherComponent(t *testing.T) {
	root := sandbox(t)
	interpreter := filepath.Join(root, "runtime path", "python.exe")
	script := filepath.Join(root, "runtime path", "llm-hud")
	cmd := obj{"installed_command": `"` + interpreter + `" -I -B "` + script + `" render claude`}
	if commandAvailable("claude", cmd) {
		t.Fatal("both missing")
	}
	write(t, interpreter, "stub")
	if err := os.Chmod(interpreter, 0755); err != nil {
		t.Fatal(err)
	}
	if commandAvailable("claude", cmd) {
		t.Fatal("script missing")
	}
	write(t, script, "readable")
	if !commandAvailable("claude", cmd) {
		t.Fatal("valid launcher")
	}
	if err := os.Remove(interpreter); err != nil {
		t.Fatal(err)
	}
	if commandAvailable("claude", cmd) {
		t.Fatal("runtime missing")
	}
	bash := filepath.Join(root, "tools", "bash.exe")
	config := obj{"tui": obj{"status_line_provider": selection}, "mcp_servers": obj{"llm-hud": obj{"command": bash, "args": []any{script, "mcp", "codex"}}}}
	if registered(config) {
		t.Fatal("missing outer command")
	}
	write(t, bash, "stub")
	if err := os.Chmod(bash, 0755); err != nil {
		t.Fatal(err)
	}
	if !registered(config) {
		t.Fatal("valid bash and script")
	}
}
func TestIndependentInspection(t *testing.T) {
	sandbox(t)
	path := configPath("codex")
	apply(t, "codex", "install", false)
	apply(t, "codex-footer", "enable", false)
	write(t, path, strings.Replace(read(t, path), StatusTool, "other", 1))
	result := Inspect("codex")
	native, footer := result.Records["codex"], result.Records["codex-footer"]
	if !result.Native || result.Configured || !yes(native.Present) || !yes(footer.Present) || !yes(native.Matches) || !yes(footer.Readable) || yes(footer.Matches) || yes(native.Restorable) || yes(footer.Restorable) || len(result.Recovery) != 0 || result.Selection != "other-mcp" {
		t.Fatalf("wrong conflict state %+v", result)
	}
	write(t, records("codex-footer", ".json"), "{")
	result = Inspect("codex")
	if !result.Native || !yes(result.Records["codex-footer"].Present) || yes(result.Records["codex-footer"].Readable) || yes(result.Records["codex"].Restorable) {
		t.Fatal(result)
	}
	if _, e := Apply("codex", "uninstall", false); e == nil {
		t.Fatal("write not blocked")
	}
}
func TestKiroDiagnosticUsesWriteValidation(t *testing.T) {
	sandbox(t)
	apply(t, "kiro", "install", false)
	path := configPath("kiro")
	data, _ := values.Decode([]byte(read(t, path)))
	values.Map(data["chat.statusLine.tui"])["date"] = "bad"
	b, _ := store.JSON(data)
	write(t, path, string(b))
	r := Inspect("kiro")
	if r.Configured || yes(r.Records["kiro"].Restorable) || r.Issue != "invalid_config" {
		t.Fatal(r)
	}
}
