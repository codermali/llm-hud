package integration

import (
	"os"
	"strings"
	"testing"

	"github.com/codermali/llm-hud/v2/internal/values"
)

func TestCodexUserExtrasAreNotOwned(t *testing.T) {
	for _, repeat := range []bool{false, true} {
		sandbox(t)
		path := configPath("codex")
		write(t, path, "[tui]\nstatus_line=[\"current-dir\"]\n")
		apply(t, "codex", "install", false)
		initial := read(t, path)
		originalRecord := read(t, records("codex", ".json"))
		withExtra := strings.Replace(initial, `"context-remaining"`, `"context-remaining", "git-branch"`, 1)
		write(t, path, withExtra)
		if repeat {
			if r := apply(t, "codex", "install", false); r.Status != "unchanged" {
				t.Fatal(r)
			}
			if read(t, records("codex", ".json")) != originalRecord {
				t.Fatal("adopted user field")
			}
		}
		write(t, path, initial)
		apply(t, "codex", "uninstall", false)
		cfg, e := parseTOML([]byte(read(t, path)))
		if e != nil || !sameValue(values.Map(cfg["tui"])["status_line"], []any{"current-dir"}) {
			t.Fatal(cfg, e)
		}
	}
}
func TestCodexRecoverOldExtrasAndPreserveAnchors(t *testing.T) {
	for _, test := range []struct {
		old, extra, want []any
		ok               bool
	}{
		{[]any{"current-dir", "git-branch"}, nil, []any{"current-dir"}, true},
		{[]any{"one", "current-dir", "two"}, []any{"one", "three", "two"}, []any{"one", "current-dir", "three", "two"}, true},
		{[]any{"one", "current-dir", "two"}, []any{"two", "one"}, nil, false},
		{[]any{"one", "two"}, []any{"two", "one"}, []any{"two", "one"}, true},
	} {
		m := obj{"original_items": test.old, "installed_items": withFields(test.old)}
		got, ok := restoredFields(withFields(test.extra), m)
		if ok != test.ok || !sameValue(got, test.want) {
			t.Fatalf("got %#v %t; want %#v %t", got, ok, test.want, test.ok)
		}
	}
}
func TestSizePreflight(t *testing.T) {
	if testing.Short() {
		t.Skip("large JSON fixture")
	}
	sandbox(t)
	path := configPath("claude")
	original := `{"other":"` + strings.Repeat("&", 6<<20) + `"}`
	write(t, path, original)
	for _, dry := range []bool{true, false} {
		if _, e := Apply("claude", "install", dry); e == nil || !strings.Contains(e.Error(), "32 MiB") {
			t.Fatalf("dry %t: %v", dry, e)
		}
		if read(t, path) != original || HasRecords("claude") {
			t.Fatal("oversized edit changed files")
		}
	}
}
func TestJournalMustBeReadableBeforePublish(t *testing.T) {
	sandbox(t)
	path := configPath("claude")
	// Valid input at the nesting limit, but too deep inside a journal.
	write(t, path, `{"statusLine":{"nested":`+strings.Repeat("[", 126)+"0"+strings.Repeat("]", 126)+"}}")
	for _, dry := range []bool{true, false} {
		if _, e := Apply("claude", "install", dry); e == nil || !strings.Contains(e.Error(), "journal") {
			t.Fatalf("dry %t: %v", dry, e)
		}
		if HasRecords("claude") {
			t.Fatal("published unreadable journal")
		}
	}
}
func TestUnpairedUnicodeDoesNotRewrite(t *testing.T) {
	sandbox(t)
	path := configPath("claude")
	bad := `{"other":"\uD800"}`
	write(t, path, bad)
	if _, e := Apply("claude", "install", false); e == nil {
		t.Fatal("accepted lossy value")
	}
	if read(t, path) != bad {
		t.Fatal("lost data")
	}
	if _, e := os.Stat(records("claude", ".json")); !os.IsNotExist(e) {
		t.Fatal("unexpected backup")
	}
}
