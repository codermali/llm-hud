// Package store implements the on-disk boundaries shared with LLM HUD 1.x.
package store

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"time"
)

var ErrChanged = errors.New("file changed outside LLM HUD; kept external edits")

type File struct {
	Path, Target string
	Data         []byte
	Exists       bool
	mode         fs.FileMode
	managed      bool
}

// Resolve the nearest existing ancestor without creating anything for dry runs.
func Target(path string) (string, error) {
	full, err := filepath.Abs(path)
	if err != nil {
		return "", err
	}
	var suffix string
	for {
		_, err := os.Lstat(full)
		if err == nil {
			target, err := filepath.EvalSymlinks(full)
			if err != nil {
				return "", err
			}
			return filepath.Join(target, suffix), nil
		}
		if !os.IsNotExist(err) || full == filepath.Dir(full) {
			return "", err
		}
		suffix = filepath.Join(filepath.Base(full), suffix)
		full = filepath.Dir(full)
	}
}
func Read(path string, managed bool) (File, error) {
	f := File{Path: path, managed: managed, mode: 0600}
	info, e := os.Lstat(path)
	if e != nil && !os.IsNotExist(e) {
		return f, e
	}
	if e == nil && managed && !info.Mode().IsRegular() {
		return f, fmt.Errorf("refusing non-regular state file %s", path)
	}
	target, err := Target(path)
	if err != nil {
		return f, err
	}
	f.Target = target
	if os.IsNotExist(e) {
		return f, nil
	}
	stat, err := os.Lstat(target)
	if err != nil {
		return f, err
	}
	if !stat.Mode().IsRegular() {
		return f, fmt.Errorf("not a regular file: %s", path)
	}
	in, err := openRegular(target)
	if err != nil {
		return f, err
	}
	defer in.Close()
	current, err := in.Stat()
	if err != nil {
		return f, err
	}
	if !os.SameFile(stat, current) || !current.Mode().IsRegular() {
		return f, ErrChanged
	}
	const maximum = 32 << 20
	f.Data, err = io.ReadAll(io.LimitReader(in, maximum+1))
	if err != nil {
		return f, err
	}
	if len(f.Data) > maximum {
		return f, errors.New("configuration exceeds 32 MiB")
	}
	f.Exists = true
	if !managed {
		f.mode = stat.Mode().Perm()
	}
	return f, nil
}
func (f File) Check() error {
	now, err := Read(f.Path, f.managed)
	if err != nil {
		return err
	}
	if f.Exists != now.Exists || f.Target != now.Target || !bytes.Equal(f.Data, now.Data) {
		return ErrChanged
	}
	return nil
}
func syncDir(dir string) {
	if d, err := os.Open(dir); err == nil {
		defer d.Close()
		_ = d.Sync()
	}
}
func (f File) Remove() error {
	if err := f.Check(); err != nil {
		return err
	}
	if !f.Exists {
		return nil
	}
	if err := os.Remove(f.Target); err != nil {
		return err
	}
	syncDir(filepath.Dir(f.Target))
	return nil
}
func (f File) Write(data []byte) error {
	if f.Exists && bytes.Equal(f.Data, data) {
		return f.Check()
	}
	dir := filepath.Dir(f.Target)
	if err := os.MkdirAll(dir, 0700); err != nil {
		return err
	}
	tmp, err := os.CreateTemp(dir, ".llm-hud-*")
	if err != nil {
		return err
	}
	defer os.Remove(tmp.Name())
	if err = tmp.Chmod(f.mode); err == nil {
		_, err = tmp.Write(data)
	}
	if err == nil {
		err = tmp.Sync()
	}
	closeErr := tmp.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	if err = f.Check(); err != nil {
		return err
	}
	if err = os.Rename(tmp.Name(), f.Target); err != nil {
		return err
	}
	syncDir(dir)
	return nil
}
func JSON(data any) ([]byte, error) {
	out, err := json.MarshalIndent(data, "", "  ")
	return append(out, '\n'), err
}

func Lock(path string) (func(), error) {
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		return nil, err
	}
	if info, err := os.Lstat(path); err == nil && !info.Mode().IsRegular() {
		return nil, errors.New("unsafe lock file")
	}
	fd, err := os.OpenFile(path, os.O_CREATE|os.O_RDWR, 0600)
	if err != nil {
		return nil, err
	}
	deadline := time.Now().Add(10 * time.Second)
	for {
		ok, err := tryLock(fd)
		if err != nil {
			fd.Close()
			return nil, err
		}
		if ok {
			break
		}
		if time.Now().After(deadline) {
			fd.Close()
			return nil, errors.New("timed out waiting for configuration lock")
		}
		time.Sleep(50 * time.Millisecond)
	}
	info, err := fd.Stat()
	current, e := os.Lstat(path)
	if err != nil || e != nil || !info.Mode().IsRegular() || !os.SameFile(current, info) {
		fd.Close()
		return nil, ErrChanged
	}
	return func() { _ = fd.Close() }, nil
}

// WriteExecutable publishes a verified executable without following a symlink.
func (f File) WriteExecutable(data []byte) error {
	f.mode = 0755
	return f.Write(data)
}
