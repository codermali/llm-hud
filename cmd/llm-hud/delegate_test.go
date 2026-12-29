package main

import (
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"
)

func TestDelegateOwnsDescendantAfterParentExit(t *testing.T) {
	if _, e := exec.LookPath("bash"); runtime.GOOS == "windows" && e != nil {
		t.Skip("old Claude hooks require bash")
	}
	t.Setenv("LLM_HUD_DELEGATING", "")
	marker := filepath.Join(t.TempDir(), "completed")
	t.Setenv("MARKER", filepath.ToSlash(marker))
	got := delegate("claude", `(sleep 1; echo completed > "$MARKER") & echo old-output`, nil)
	if got != "old-output" {
		t.Fatalf("parent output lost: %q", got)
	}
	time.Sleep(1100 * time.Millisecond)
	if _, e := os.Stat(marker); !os.IsNotExist(e) {
		t.Fatalf("child outlived its parent: %v", e)
	}
}

func TestRenderRechecksExpiryAfterDelegate(t *testing.T) {
	if _, e := exec.LookPath("bash"); runtime.GOOS == "windows" && e != nil {
		t.Skip("old Claude hooks require bash")
	}
	dir := testEnv(t)
	t.Setenv("LLM_HUD_DELEGATING", "")
	path := filepath.Join(dir, "claude.json")
	if err := os.WriteFile(path, []byte(`{"statusLine":{"type":"command","command":"sleep 1; echo old"}}`), 0600); err != nil {
		t.Fatal(err)
	}
	cli(t, "", 0, "install", "--provider", "claude")
	expiry := float64(time.Now().UnixMilli())/1000 + 0.5
	msg := fmt.Sprintf(`{"rate_limits":{"five_hour":{"used_percentage":66,"resets_at":%.3f}}}`, expiry)
	out := cli(t, msg, 0, "render", "claude", "--no-color")
	if !strings.Contains(out, "old") || !strings.Contains(out, "pending") || strings.Contains(out, "66%") {
		t.Fatal(out)
	}
}
