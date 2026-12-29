package store

import (
	"errors"
	"os"
	"path/filepath"
	"runtime"
	"testing"
)

func TestModeChangeConflicts(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("POSIX modes")
	}
	path := filepath.Join(t.TempDir(), "settings")
	if err := os.WriteFile(path, []byte("original"), 0644); err != nil {
		t.Fatal(err)
	}
	if err := os.Chmod(path, 0644); err != nil {
		t.Fatal(err)
	}
	f, err := Read(path, false)
	if err != nil {
		t.Fatal(err)
	}
	if err = os.Chmod(path, 0600); err != nil {
		t.Fatal(err)
	}
	if err = f.Write([]byte("changed")); !errors.Is(err, ErrChanged) {
		t.Fatalf("expected mode conflict: %v", err)
	}
	now, err := Read(path, false)
	if err != nil || string(now.Data) != "original" || now.mode != 0600 {
		t.Fatal("permission or contents changed", err)
	}
}
func TestRejectUnreadableOutput(t *testing.T) {
	path := filepath.Join(t.TempDir(), "sub", "settings")
	f, err := Read(path, false)
	if err != nil {
		t.Fatal(err)
	}
	oversized := make([]byte, MaxFileBytes+1)
	if CheckSize(oversized[:MaxFileBytes]) != nil {
		t.Fatal("boundary should fit")
	}
	if err = f.Write(oversized); err == nil {
		t.Fatal("oversized output published")
	}
	if _, err = os.Stat(filepath.Dir(path)); !os.IsNotExist(err) {
		t.Fatal("write created directory")
	}
}

func TestReadOnlyPermissionAndSameDataConflict(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("POSIX mode bits")
	}
	path := filepath.Join(t.TempDir(), "cfg")
	if err := os.WriteFile(path, []byte("saved"), 0600); err != nil {
		t.Fatal(err)
	}
	f, err := Read(path, false)
	if err != nil {
		t.Fatal(err)
	}
	if err = os.Chmod(path, 0400); err != nil {
		t.Fatal(err)
	}
	if err = f.Write([]byte("saved")); !errors.Is(err, ErrChanged) {
		t.Fatalf("missed mode change: %v", err)
	}
	readOnly, err := Read(path, false)
	if err != nil {
		t.Fatal(err)
	}
	if err = readOnly.Write([]byte("changed")); err != nil {
		t.Fatal(err)
	}
	got, err := os.Stat(path)
	if err != nil || got.Mode().Perm() != 0400 {
		t.Fatal("widened read-only permissions", err)
	}
}
