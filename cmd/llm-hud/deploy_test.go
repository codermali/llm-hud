package main

import (
	"bytes"
	"crypto/sha256"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"

	"github.com/codermali/llm-hud/v2/internal/store"
)

func deployPaths(t *testing.T) (string, string) {
	t.Helper()
	dir := testEnv(t)
	// --version in the installed test binary must follow the regular entry point.
	t.Setenv("LLM_HUD_TEST_CHILD", "1")
	name := "llm-hud"
	if runtime.GOOS == "windows" {
		name += ".exe"
	}
	return filepath.Join(dir, "bin", name), filepath.Join(dir, "runtime")
}
func put(t *testing.T, path string, data []byte, mode os.FileMode) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, data, mode); err != nil {
		t.Fatal(err)
	}
}
func expectContents(t *testing.T, path string, want []byte) {
	t.Helper()
	data, err := os.ReadFile(path)
	if err != nil || !bytes.Equal(data, want) {
		t.Fatalf("contents of %s differ, error %v", path, err)
	}
}

func TestFreshDeploymentAndFailedVersionCheck(t *testing.T) {
	dest, _ := deployPaths(t)
	t.Setenv("LLM_HUD_TEST_HELP", "version-fail")
	if err := deploy(); err == nil || !strings.Contains(err.Error(), "version check") {
		t.Fatalf("expected probe error: %v", err)
	}
	if _, err := os.Lstat(dest); !os.IsNotExist(err) {
		t.Fatal("failed installation left a launcher", err)
	}
	t.Setenv("LLM_HUD_TEST_HELP", "")
	if err := deploy(); err != nil {
		t.Fatal(err)
	}
	own, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(own)
	if err != nil {
		t.Fatal(err)
	}
	expectContents(t, dest, data)
	if _, err = os.Stat(os.Getenv("LLM_HUD_STATE_DIR")); !os.IsNotExist(err) {
		t.Fatal("deployment touched user settings")
	}
}

func TestRefuseUnownedLauncherAndUnsafePaths(t *testing.T) {
	dest, root := deployPaths(t)
	prior := []byte("personal program")
	put(t, dest, prior, 0700)
	if err := deploy(); err == nil || !strings.Contains(err.Error(), "unmanaged") {
		t.Fatalf("overwrite allowed: %v", err)
	}
	expectContents(t, dest, prior)
	for _, bad := range []string{"relative", root + "\ninvalid"} {
		t.Setenv("LLM_HUD_INSTALL_DIR", bad)
		if err := deploy(); err == nil {
			t.Errorf("accepted %q", bad)
		}
	}
	t.Setenv("HOME", "")
	t.Setenv("USERPROFILE", "")
	t.Setenv("LLM_HUD_INSTALL_DIR", "")
	if err := deploy(); err == nil {
		t.Error("inferred an install root without a home")
	}
}

func TestLegacyLauncherBackupAndRollback(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("Windows uses a separate .exe alongside the 1.x wrapper")
	}
	dest, root := deployPaths(t)
	root = filepath.Join(root, "old users")
	t.Setenv("LLM_HUD_INSTALL_DIR", root)
	want, err := store.Target(filepath.Join(root, "bin", "llm-hud"))
	if err != nil {
		t.Fatal(err)
	}
	prior := []byte("#!/bin/sh\n# llm-hud-managed-launcher-v1\nexec /usr/bin/python3 -I -B '" + want + "' \"$@\"\n")
	put(t, dest, prior, 0700)
	file, err := store.Read(dest, true)
	if err != nil {
		t.Fatal(err)
	}
	record := filepath.Join(root, ".llm-hud-launcher-state.json")
	if managedExecutable(file, root) {
		t.Fatal("marker alone should not establish ownership")
	}
	for _, data := range []string{"bad json", `{"schema":1,"launcher_path":"/different"}`} {
		put(t, record, []byte(data), 0600)
		if managedExecutable(file, root) {
			t.Fatal("accepted a mismatched marker")
		}
	}
	data, _ := json.Marshal(obj{"schema": 1, "launcher_path": file.Target})
	put(t, record, data, 0600)
	backup := filepath.Join(root, "go-backups", fmt.Sprintf("%x", sha256.Sum256(prior)), "llm-hud")
	put(t, backup, []byte("other backup"), 0700)
	if err := deploy(); err == nil || !strings.Contains(err.Error(), "backup differs") {
		t.Fatalf("unexpected error: %v", err)
	}
	expectContents(t, backup, []byte("other backup"))
	expectContents(t, dest, prior)
	if err = os.Remove(backup); err != nil {
		t.Fatal(err)
	}
	t.Setenv("LLM_HUD_TEST_HELP", "version-fail")
	if err = deploy(); err == nil || !strings.Contains(err.Error(), "version check") {
		t.Fatalf("unexpected probe: %v", err)
	}
	expectContents(t, backup, prior)
	expectContents(t, dest, prior)
	stat, err := os.Stat(dest)
	if err != nil || stat.Mode().Perm() != 0700 {
		t.Fatal("rollback did not restore permissions")
	}
	t.Setenv("LLM_HUD_TEST_HELP", "")
	if err = deploy(); err != nil {
		t.Fatal(err)
	}
	expectContents(t, backup, prior)
	data, err = os.ReadFile(dest)
	if err != nil || bytes.Equal(data, prior) {
		t.Fatal("deployment did not replace wrapper")
	}
}

func TestKeepEditedLegacyLauncher(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("1.x shell launcher")
	}
	dest, root := deployPaths(t)
	root = filepath.Join(root, "Jane's Home")
	t.Setenv("LLM_HUD_INSTALL_DIR", root)
	path, err := store.Target(filepath.Join(root, "bin", "llm-hud"))
	if err != nil {
		t.Fatal(err)
	}
	script := "#!/bin/sh\n# llm-hud-managed-launcher-v1\nexec '/opt/Jane'\"'\"'s Python/python3' -I -B '" +
		strings.ReplaceAll(path, "'", `'"'"'`) + "' \"$@\"\n"
	put(t, dest, []byte(script), 0755)
	file, err := store.Read(dest, true)
	if err != nil {
		t.Fatal(err)
	}
	record := filepath.Join(root, ".llm-hud-launcher-state.json")
	for _, schema := range []int{2, 1} {
		data, err := json.Marshal(obj{"schema": schema, "launcher_path": file.Target})
		if err != nil {
			t.Fatal(err)
		}
		put(t, record, data, 0600)
		if managedExecutable(file, root) != (schema == 1) {
			t.Errorf("unexpected ownership result for schema %d", schema)
		}
	}
	for _, edit := range []string{
		strings.Replace(script, "-I -B", "-X dev -I -B", 1),
		strings.Replace(script, "-I -B", "-I -B\nexec", 1),
		strings.Replace(script, "'/opt/", "'opt/", 1),
		strings.Replace(script, "-I -B ", "-I -B /other", 1),
	} {
		file.Data = []byte(edit)
		if managedExecutable(file, root) {
			t.Error("would overwrite an edited launcher")
		}
	}
	edited := []byte(strings.Replace(script, "-I -B", "-B", 1))
	put(t, dest, edited, 0755)
	if err := deploy(); err == nil || !strings.Contains(err.Error(), "unmanaged") {
		t.Fatalf("expected refusal, got %v", err)
	}
	expectContents(t, dest, edited)
	if _, err := os.Stat(filepath.Join(root, "go-backups")); !os.IsNotExist(err) {
		t.Fatal("refusal must precede backup creation")
	}
}
