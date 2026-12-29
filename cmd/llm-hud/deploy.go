package main

import (
	"bytes"
	"crypto/sha256"
	"debug/buildinfo"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"

	"github.com/codermali/llm-hud/v2/internal/store"
	"github.com/codermali/llm-hud/v2/internal/values"
)

func managedExecutable(old store.File, root string) bool {
	if !old.Exists {
		return true
	}
	if info, e := buildinfo.Read(bytes.NewReader(old.Data)); e == nil {
		return info.Path == "github.com/codermali/llm-hud/v2/cmd/llm-hud"
	}
	// Only replace an old Python launcher if its ownership record and stable
	// entry point agree. Leave the old immutable runtimes available for rollback.
	if !bytes.HasPrefix(old.Data, []byte("#!/bin/sh\n# llm-hud-managed-launcher-v1\nexec ")) {
		return false
	}
	marker, e := store.Read(filepath.Join(root, ".llm-hud-launcher-state.json"), true)
	if e != nil || !marker.Exists {
		return false
	}
	m, e := values.Decode(marker.Data)
	if e != nil || m["launcher_path"] != old.Target {
		return false
	}
	expected, e := store.Target(filepath.Join(root, "bin", "llm-hud"))
	if e != nil {
		return false
	}
	quoted := strings.ReplaceAll(expected, "'", `'"'"'`)
	return strings.HasSuffix(string(old.Data), expected+" \"$@\"\n") || strings.HasSuffix(string(old.Data), "'"+quoted+"' \"$@\"\n")
}

// Deploy from a separate, already verified artifact. A failed executable
// smoke test rolls back this swap, never any independent client transaction.
func deploy() error {
	home, e := os.UserHomeDir()
	if e != nil {
		return e
	}
	dir, root := os.Getenv("LLM_HUD_BIN_DIR"), os.Getenv("LLM_HUD_INSTALL_DIR")
	if dir == "" {
		dir = filepath.Join(home, ".local", "bin")
	}
	if root == "" {
		root = filepath.Join(home, ".local", "share", "llm-hud")
	}
	for _, p := range []string{root, dir} {
		if !filepath.IsAbs(p) || strings.ContainsAny(p, "\r\n") || filepath.Dir(filepath.Clean(p)) == filepath.Clean(p) {
			return errors.New("expected absolute, non-root installation paths")
		}
	}
	name := "llm-hud"
	if runtime.GOOS == "windows" {
		name += ".exe"
	}
	dest := filepath.Join(dir, name)
	self, e := os.Executable()
	if e != nil {
		return e
	}
	data, e := os.ReadFile(self)
	if e != nil {
		return e
	}
	unlock, e := store.Lock(filepath.Join(root, ".llm-hud-update.lock"))
	if e != nil {
		return e
	}
	defer unlock()
	old, e := store.Read(dest, true)
	if e != nil {
		return e
	}
	if !managedExecutable(old, root) {
		return fmt.Errorf("refusing to replace unmanaged launcher %s", dest)
	}
	if !bytes.Equal(old.Data, data) {
		if old.Exists {
			backup := filepath.Join(root, "go-backups", fmt.Sprintf("%x", sha256.Sum256(old.Data)), name)
			save, e := store.Read(backup, true)
			if e != nil {
				return e
			}
			if save.Exists && !bytes.Equal(save.Data, old.Data) {
				return errors.New("previous binary backup differs; left launcher untouched")
			}
			if e = save.WriteExecutable(old.Data); e != nil {
				return e
			}
			fmt.Println("Previous launcher saved at", save.Target)
		}
		if e = old.WriteExecutable(data); e != nil {
			return e
		}
	}
	out, probeErr := probe(dest, "", nil, nil, "--version")
	if probeErr != nil || strings.TrimSpace(string(out)) != "llm-hud "+version {
		active := old
		active.Data = data
		active.Exists = true
		failure := errors.New("installed launcher failed its version check")
		if old.Exists {
			return errors.Join(failure, active.WriteExecutable(old.Data))
		}
		return errors.Join(failure, active.Remove())
	}
	fmt.Printf("LLM HUD %s installed at %s\n", version, dest)
	return nil
}
