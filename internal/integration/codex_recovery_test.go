package integration

import (
	"errors"
	"github.com/codermali/llm-hud/v2/internal/store"
	"github.com/codermali/llm-hud/v2/internal/values"
	"os"
	"testing"
)

func TestCodexInterruptedRestoreNeedsOriginalAnchors(t *testing.T) {
	for _, op := range []string{"install", "uninstall"} {
		for _, test := range []struct {
			name, current string
			conflict      bool
		}{
			{"external", `[tui]
status_line = ["external"]
`, true},
			{"deleted", "[tui]\n", true},
			{"restored-and-extended", `[tui]
status_line = ["git-branch","added"]
`, false},
		} {
			t.Run(op+"/"+test.name, func(t *testing.T) {
				sandbox(t)
				path := configPath("codex")
				write(t, path, "[tui]\nstatus_line = [\"git-branch\"]\n")
				apply(t, "codex", "install", false)
				record := records("codex", ".json")
				state, _ := values.Decode([]byte(read(t, record)))
				journal := obj{"schema": 1, "op": op, "previous_state": nil, "pending_state": nil}
				if op == "install" {
					journal["pending_state"] = state
				} else {
					journal["previous_state"] = state
				}
				b, err := store.JSON(journal)
				if err != nil {
					t.Fatal(err)
				}
				write(t, records("codex", ".journal.json"), string(b))
				write(t, path, test.current)
				_, err = Apply("codex", "uninstall", false)
				if read(t, path) != test.current {
					t.Fatal("rewrote external edit")
				}
				if test.conflict {
					if !errors.Is(err, ErrConflict) {
						t.Fatalf("expected conflict, got %v", err)
					}
					saved, e := values.Decode([]byte(read(t, record)))
					if e != nil || !sameValue(saved, state) {
						t.Fatal("lost original record")
					}
				} else if err != nil || HasRecords("codex") {
					t.Fatalf("failed cleanup: %v", err)
				}
			})
		}
	}
}

func TestCodexInterruptedUninstallAfterDeletingUnownedField(t *testing.T) {
	sandbox(t)
	path := configPath("codex")
	write(t, path, "[tui]\nstatus_line=[\"current-dir\",\"git-branch\"]\n")
	apply(t, "codex", "install", false)
	b, err := editTOML([]byte(read(t, path)), "tui", "status_line", withFields(nil))
	if err != nil {
		t.Fatal(err)
	}
	write(t, path, string(b))
	o, err := load("codex", false)
	if err != nil {
		t.Fatal(err)
	}
	p, err := o.prepare("uninstall")
	if err != nil {
		t.Fatal(err)
	}
	tx, err := o.preflight(p)
	if err != nil {
		t.Fatal(err)
	}
	// Crash after the config write but before state and journal cleanup.
	write(t, o.journal.Path, string(tx.journal))
	write(t, path, string(tx.config))
	apply(t, "codex", "uninstall", false)
	if _, err := os.Lstat(o.state.Path); !os.IsNotExist(err) {
		t.Fatal(err)
	}
	cfg, _ := parseTOML([]byte(read(t, path)))
	current, _, _ := statusLine(cfg)
	if !sameValue(current, []any{"current-dir"}) {
		t.Fatal(current)
	}
}

func TestCodexJournalChecksPresenceAndShape(t *testing.T) {
	current := obj{"tui": obj{"status_line": []any{}}}
	prev := obj{"original_present": false, "original_items": []any{}}
	if matchCodex(current, prev, true) {
		t.Fatal("explicit empty array is not absent")
	}
	if !matchCodex(obj{}, prev, true) {
		t.Fatal("absent field did not match absent original")
	}
	for _, raw := range []any{true, []any{7}, []any{"current-dir"}} {
		if _, e := codexRestoreComplete(current, prev, obj{"restored_status_line": raw}); e == nil {
			t.Fatal("malformed restore target accepted", raw)
		}
	}
}
