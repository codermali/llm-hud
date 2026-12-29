package integration

import (
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/codermali/llm-hud/v2/internal/store"
	"github.com/codermali/llm-hud/v2/internal/values"
)

func TestInvalidJournalKeepsBothRecoveryAndConfig(t *testing.T) {
	sandbox(t)
	apply(t, "claude", "install", false)
	config, state, journal := configPath("claude"), records("claude", ".json"), records("claude", ".journal.json")
	original, backup := read(t, config), read(t, state)
	for _, data := range []string{
		`{`,
		`{"schema":2,"op":"install"}`,
		`{"schema":1,"op":"install","pending_state":[] }`,
		`{"schema":1,"op":"install","pending_state":{"schema":99}}`,
		`{"schema":1,"op":"install"}`,
		`{"schema":1,"op":"uninstall"}`,
		`{"schema":1,"op":"unknown"}`,
	} {
		write(t, journal, data)
		for _, dry := range []bool{true, false} {
			if _, err := Apply("claude", "uninstall", dry); err == nil {
				t.Fatalf("accepted journal %q (dry=%v)", data, dry)
			}
			if read(t, config) != original || read(t, state) != backup || read(t, journal) != data {
				t.Fatalf("changed files for %q", data)
			}
		}
	}
}

func TestCodexPendingPeerAndScopedForget(t *testing.T) {
	for _, id := range []string{"codex", "codex-footer"} {
		t.Run(id, func(t *testing.T) {
			sandbox(t)
			apply(t, "codex", "install", false)
			apply(t, "codex-footer", "enable", false)
			other := "codex"
			if id == other {
				other = "codex-footer"
			}
			path := configPath(id)
			journal := records(id, ".journal.json")
			write(t, journal, "interrupted")
			cfg, peer := read(t, path), read(t, records(other, ".json"))
			for _, dry := range []bool{true, false} {
				if _, err := Apply(other, "install", dry); err == nil || !strings.Contains(err.Error(), "pending "+id) {
					t.Fatalf("did not protect %s: %v", id, err)
				}
			}
			if _, err := Apply(id, "forget", true); err == nil || read(t, journal) != "interrupted" {
				t.Fatal("forget with dry run must fail without deletion")
			}
			if result := apply(t, id, "forget", false); result.Status != "forgotten" || HasRecords(id) {
				t.Fatal(result)
			}
			if read(t, path) != cfg || read(t, records(other, ".json")) != peer {
				t.Fatal("removed more than the selected recovery record")
			}
		})
	}
}

func TestCommitFailureRestoresPreviousState(t *testing.T) {
	for _, tc := range []string{"fresh", "reconfigure", "external-edit"} {
		t.Run(tc, func(t *testing.T) {
			home := sandbox(t)
			state := records("claude", ".json")
			cfg := configPath("claude")
			write(t, cfg, `{"theme":"dark"}`)
			if tc == "reconfigure" {
				apply(t, "claude", "install", false)
				next := filepath.Join(home, "new.exe")
				if err := os.WriteFile(next, []byte("test"), 0755); err != nil {
					t.Fatal(err)
				}
				t.Setenv("LLM_HUD_COMMAND_PATH", next)
			}
			o, err := load("claude", false)
			if err != nil {
				t.Fatal(err)
			}
			plan, err := o.prepare("install")
			if err != nil {
				t.Fatal(err)
			}
			tx, err := o.preflight(plan)
			if err != nil || !tx.stateChanged || !tx.configChanged {
				t.Fatalf("expected changes to both files: %v", err)
			}
			if tc == "external-edit" {
				write(t, cfg, `{"theme":"light"}`)
			} else {
				// Trigger a write failure after the journal and pending state
				// have been published, regardless of OS and file permissions.
				tx.config = make([]byte, store.MaxFileBytes+1)
			}
			before := read(t, cfg)
			err = o.commit(tx)
			if tc == "external-edit" {
				if !errors.Is(err, store.ErrChanged) {
					t.Fatal(err)
				}
			} else if err == nil || !strings.Contains(err.Error(), "32 MiB") {
				t.Fatalf("expected a size error: %v", err)
			}
			if _, err := os.Lstat(o.journal.Path); !os.IsNotExist(err) || read(t, cfg) != before {
				t.Fatal("left journal or changed config")
			}
			if o.state.Exists {
				if read(t, state) != string(o.state.Data) {
					t.Fatal("previous recovery record was not restored")
				}
			} else if HasRecords("claude") {
				t.Fatal("failed install left a recovery record")
			}
			apply(t, "claude", "install", false)
			apply(t, "claude", "uninstall", false)
			if HasRecords("claude") {
				t.Fatal("retry left recovery state")
			}
		})
	}
}

func TestClaudeSchemaOneRestoresPriorCommand(t *testing.T) {
	sandbox(t)
	cfg, state := configPath("claude"), records("claude", ".json")
	original := `{"statusLine":{"type":"command","command":"my-status","padding":4,"refreshInterval":90}}`
	write(t, cfg, original)
	apply(t, "claude", "install", false)
	// Schema 1 stored the command separately and omitted refreshInterval
	// from the installed line, retaining it in the original for restoration.
	for _, path := range []string{cfg, state} {
		doc, err := values.Decode([]byte(read(t, path)))
		if err != nil {
			t.Fatal(err)
		}
		if path == cfg {
			delete(values.Map(doc["statusLine"]), "refreshInterval")
		} else {
			doc["schema"] = 1
			delete(doc, "installed_status_line")
		}
		data, err := store.JSON(doc)
		if err != nil {
			t.Fatal(err)
		}
		write(t, path, string(data))
	}
	if pad, cmd := RenderSettings("claude"); pad != 4 || cmd != "my-status" || !Inspect("claude").Configured {
		t.Fatal(pad, cmd)
	}
	apply(t, "claude", "uninstall", false)
	want, _ := values.Decode([]byte(original))
	got, err := values.Decode([]byte(read(t, cfg)))
	if err != nil || !sameValue(want, got) || HasRecords("claude") {
		t.Fatal(got, err)
	}
}
