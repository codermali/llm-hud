package store

import (
	"errors"
	"os"
	"path/filepath"
	"testing"
)

func TestLockExcludesOtherHandlesAndReleases(t *testing.T) {
	path := filepath.Join(t.TempDir(), "state", "provider.lock")
	release, err := Lock(path)
	if err != nil {
		t.Fatal(err)
	}
	other, err := os.OpenFile(path, os.O_RDWR, 0600)
	if err != nil {
		release()
		t.Fatal(err)
	}
	defer other.Close()
	acquired, err := tryLock(other)
	release()
	if err != nil || acquired {
		t.Fatal("second handle was not excluded", err)
	}
	if acquired, err := tryLock(other); err != nil || !acquired {
		t.Fatal("file stayed locked after release", err)
	}
}

func TestParentReplacedBeforeWrite(t *testing.T) {
	root := t.TempDir()
	dir := filepath.Join(root, "state")
	path := filepath.Join(dir, "settings")
	f, err := Read(path, true)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(dir, []byte("user file"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := f.Write([]byte("changed")); err == nil {
		t.Fatal("write succeeded through a non-directory")
	}
	for _, lock := range []string{root, filepath.Join(dir, "state.lock")} {
		if release, err := Lock(lock); err == nil {
			release()
			t.Fatalf("accepted lock path %s", lock)
		}
	}
	if data, err := os.ReadFile(dir); err != nil || string(data) != "user file" {
		t.Fatal("changed parent file", err)
	}
}

func TestStaleCleanupAndRestoreLeaveUserEdits(t *testing.T) {
	path := filepath.Join(t.TempDir(), "settings")
	if err := os.WriteFile(path, []byte("original"), 0600); err != nil {
		t.Fatal(err)
	}
	before, err := Read(path, false)
	if err != nil {
		t.Fatal(err)
	}
	published, err := before.Replace([]byte("pending"))
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte("user edit"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := published.Restore(before); !errors.Is(err, ErrChanged) {
		t.Fatalf("stale restore: %v", err)
	}
	if err := published.Remove(); !errors.Is(err, ErrChanged) {
		t.Fatalf("stale cleanup: %v", err)
	}
	if data, err := os.ReadFile(path); err != nil || string(data) != "user edit" {
		t.Fatal("lost external edit", err)
	}
	if err := os.Remove(path); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(path, 0700); err != nil {
		t.Fatal(err)
	}
	if err := published.Remove(); err == nil {
		t.Fatal("removed a directory during cleanup")
	}
	if info, err := os.Stat(path); err != nil || !info.IsDir() {
		t.Fatal("directory was removed", err)
	}
}

func TestSnapshotRejectsOversize(t *testing.T) {
	dir := t.TempDir()
	path := filepath.Join(dir, "config")
	if err := os.WriteFile(path, nil, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Truncate(path, MaxFileBytes+1); err != nil {
		t.Fatal(err)
	}
	if _, err := Read(path, false); err == nil {
		t.Fatal("accepted a truncated snapshot")
	}
}

func TestDanglingLinkCannotBecomeLock(t *testing.T) {
	dir := t.TempDir()
	link := filepath.Join(dir, "link")
	if err := os.Symlink(filepath.Join(dir, "missing"), link); err != nil {
		t.Skip(err)
	}
	if _, err := Read(link, false); err == nil {
		t.Fatal("dangling link treated as an absent file")
	}
	if release, err := Lock(link); err == nil {
		release()
		t.Fatal("created lock through dangling link")
	}
	if _, err := os.Lstat(filepath.Join(dir, "missing")); !os.IsNotExist(err) {
		t.Fatal("created symlink target", err)
	}
}
