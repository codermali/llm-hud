package main

import (
	"os"
	"path/filepath"
	"testing"
	"time"
)

// Exercise the native cmd.exe /c path even when Git Bash is not installed.
// Wait for the actual child to signal readiness, so a spawn failure cannot
// be mistaken for successful cleanup.
func TestNativeWindowsDelegateClosesJob(t *testing.T) {
	dir := t.TempDir()
	t.Chdir(dir)
	helper, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	marker := filepath.Join(dir, "child")
	t.Setenv("PATH", filepath.Join(os.Getenv("SystemRoot"), "System32"))
	t.Setenv("LLM_HUD_TEST_CHILD", "1")
	t.Setenv("LLM_HUD_TEST_EXE", helper)
	t.Setenv("LLM_HUD_TEST_MARKER", marker)
	t.Setenv("LLM_HUD_DELEGATING", "")
	script := "@echo off\r\nstart \"\" /b \"%LLM_HUD_TEST_EXE%\" delegate-sleeper\r\n:waiting\r\nif not exist \"%LLM_HUD_TEST_MARKER%.started\" goto waiting\r\necho old-output\r\n"
	if err = os.WriteFile("launch.cmd", []byte(script), 0600); err != nil {
		t.Fatal(err)
	}
	got := delegate("agy", `.\launch.cmd`, nil)
	if got != "old-output" {
		t.Fatalf("missing parent output: %q", got)
	}
	if _, err = os.Stat(marker + ".started"); err != nil {
		t.Fatal("child never started", err)
	}
	time.Sleep(1400 * time.Millisecond)
	if _, err = os.Stat(marker + ".finished"); !os.IsNotExist(err) {
		t.Fatalf("job leaked a child: %v", err)
	}
}
