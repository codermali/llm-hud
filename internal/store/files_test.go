package store

import (
	"errors"
	"os"
	"path/filepath"
	"testing"
)

func TestSymlinkPolicy(t *testing.T) {
	dir := t.TempDir()
	target := filepath.Join(dir, "target")
	if err := os.WriteFile(target, []byte("abc"), 0600); err != nil {
		t.Fatal(err)
	}
	link := filepath.Join(dir, "link")
	if err := os.Symlink(target, link); err != nil {
		t.Skip(err)
	}
	if _, e := Read(link, true); e == nil {
		t.Fatal("followed symlink for private state")
	}
	f, e := Read(link, false)
	if e != nil {
		t.Fatal(e)
	}
	if e = f.Write([]byte("updated")); e != nil {
		t.Fatal(e)
	}
	b, _ := os.ReadFile(target)
	if string(b) != "updated" {
		t.Fatal(string(b))
	}
	if _, err := os.Readlink(link); err != nil {
		t.Fatal("link replaced")
	}
}
func TestReadCheckWrite(t *testing.T) {
	path := filepath.Join(t.TempDir(), "sub", "file")
	f, e := Read(path, true)
	if e != nil {
		t.Fatal(e)
	}
	if err := f.Write([]byte("abc")); err != nil {
		t.Fatal(err)
	}
	if err := f.Write([]byte("more")); !errors.Is(err, ErrChanged) {
		t.Fatalf("stale write: %v", err)
	}
	cur, e := Read(path, true)
	if e != nil {
		t.Fatal(e)
	}
	if err := cur.Remove(); err != nil {
		t.Fatal(err)
	}
}
