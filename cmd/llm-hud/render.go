package main

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"time"

	"golang.org/x/term"

	"github.com/codermali/llm-hud/v2/internal/hud"
	"github.com/codermali/llm-hud/v2/internal/integration"
	"github.com/codermali/llm-hud/v2/internal/store"
	"github.com/codermali/llm-hud/v2/internal/values"
)

func styles(path string) (hud.Styles, error) {
	explicit := path != "" || os.Getenv("LLM_HUD_CONFIG") != ""
	if path == "" {
		path = integration.StylePath()
		if path == "" {
			if explicit {
				return nil, errors.New("LLM_HUD_CONFIG must resolve to an absolute path")
			}
			return nil, nil
		}
	}
	info, e := os.Stat(path)
	if os.IsNotExist(e) && !explicit {
		return nil, nil
	}
	if e != nil {
		return nil, e
	}
	if !info.Mode().IsRegular() || info.Size() > 65536 {
		return nil, errors.New("expected regular configuration file up to 64 KiB")
	}
	f, e := os.Open(path)
	if e != nil {
		return nil, e
	}
	defer f.Close()
	data, e := io.ReadAll(io.LimitReader(f, 65537))
	if e != nil || len(data) > 65536 {
		return nil, errors.New("invalid configuration file")
	}
	return hud.ParseStyles(data)
}
func renderer(styles hud.Styles, id string, color bool) hud.Renderer {
	if id == "codex-watch" {
		id = "codex"
	}
	style, ok := styles[id]
	if !ok {
		style = hud.Default()
	}
	return hud.Renderer{Style: style, Color: color && os.Getenv("NO_COLOR") == "", Home: integration.Home(), Now: time.Now()}
}
func columns() int {
	if n, _ := strconv.Atoi(os.Getenv("COLUMNS")); n > 0 {
		return n
	}
	w, _, _ := term.GetSize(int(os.Stdout.Fd()))
	if w <= 0 {
		return 120
	}
	return w
}
func preview(o options) error {
	st, e := styles(o.config)
	if e != nil {
		return fmt.Errorf("invalid display configuration: %w", e)
	}
	if o.width == 0 {
		o.width = columns()
	}
	var parts []string
	for _, id := range []string{"claude", "agy", "codex", "codex-watch"} {
		if o.target == "all" || o.target == id {
			parts = append(parts, renderer(st, id, !o.noColor).Preview(id, o.width))
		}
	}
	fmt.Println(strings.Join(parts, "\n\n"))
	return nil
}

// Local age is how long ago we saw a value/reset pair. It is never an
// estimate of the provider's last refresh. Keep six samples, no session IDs.
func observe(snapshot *hud.Snapshot, now time.Time) {
	dir := integration.StateDir()
	if dir == "" {
		return
	}
	path := filepath.Join(dir, "observations", "claude.json")
	f, e := store.Read(path, true)
	if e != nil || len(f.Data) > 8192 {
		return
	}
	cache, _ := values.Decode(f.Data)
	history := values.Map(cache["windows"])
	if n, _ := values.Int(cache["schema"]); n != 1 || history == nil {
		history = obj{}
	}
	next := obj{}
	changed := false
	for name, label := range map[string]string{"five_hour": "5h", "seven_day": "7d", "spend_limit": "spend"} {
		entry := values.Map(history[name])
		all := append([]any{entry}, values.List(entry["previous"])...)
		var recent []any
		for _, old := range all {
			item := values.Map(old)
			ts, ok := values.Num(item["observed_at"])
			if ok && ts <= float64(now.Unix()) && float64(now.Unix())-ts < 7*86400 {
				recent = append(recent, obj{"used": item["used"], "resets_at": item["resets_at"], "observed_at": ts})
			}
			if len(recent) >= 6 {
				break
			}
		}
		for i, w := range snapshot.Windows {
			if w.Label != label || w.Missing {
				continue
			}
			var reset any
			if !w.Reset.IsZero() {
				reset = w.Reset.Unix()
			}
			found := false
			for _, row := range recent {
				m := values.Map(row)
				n, ok := values.Num(m["used"])
				stamp, hasReset := values.Num(m["resets_at"])
				if ok && n == w.Value && ((!hasReset && reset == nil) || (hasReset && int64(stamp) == reset)) {
					t, _ := values.Num(m["observed_at"])
					snapshot.Windows[i].Age = now.Sub(time.Unix(int64(t), 0))
					found = true
					break
				}
			}
			if !found {
				recent = append([]any{obj{"used": w.Value, "resets_at": reset, "observed_at": now.Unix()}}, recent...)
				changed = true
			}
		}
		if len(recent) > 0 {
			first := values.Map(recent[0])
			if len(recent) > 1 {
				first["previous"] = recent[1:min(6, len(recent))]
			}
			next[name] = first
		}
	}
	if changed {
		if data, e := store.JSON(obj{"schema": 1, "windows": next}); e == nil && len(data) <= 8192 {
			_ = f.Write(data)
		}
	}
}
func delegate(id, command string, data []byte) string {
	if command == "" || os.Getenv("LLM_HUD_DELEGATING") != "" {
		return ""
	}
	timeout := 5 * time.Second
	if id == "agy" {
		timeout = 3500 * time.Millisecond
	}
	shell, flag := "/bin/sh", "-c"
	if runtime.GOOS == "windows" {
		shell = "bash"
		if id == "agy" {
			shell = "cmd.exe"
			flag = "/c"
		}
	}
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	cmd := process(ctx, shell, flag, command)
	cmd.Env = append(os.Environ(), "LLM_HUD_DELEGATING=1")
	cmd.Stdin = bytes.NewReader(data)
	out := &boundedBuffer{limit: 1 << 20}
	cmd.Stdout = out
	err := runDelegate(cmd)
	// A completed parent may have left the pipe open in a descendant.
	// Keep its bounded output once that group is cleaned up.
	if ctx.Err() != nil || out.overflow || (err != nil && !errors.Is(err, exec.ErrWaitDelay)) {
		return ""
	}
	return strings.TrimRight(strings.ToValidUTF8(out.String(), "�"), "\r\n")
}
func render(o options) error {
	const maxInput = 16 << 20
	data, e := io.ReadAll(io.LimitReader(os.Stdin, maxInput+1))
	if e != nil {
		return e
	}
	if len(data) > maxInput {
		return errors.New("input too large")
	}
	payload, _ := values.Decode(data)
	st, _ := styles("")
	r := renderer(st, o.target, !o.noColor)
	width, _ := strconv.Atoi(os.Getenv("COLUMNS"))
	padding, cmd := integration.RenderSettings(o.target)
	snapshot := hud.FromPayload(o.target, payload, width, padding, r.Now)
	if o.target == "claude" {
		observe(&snapshot, r.Now)
	}
	if old := delegate(o.target, cmd, data); old != "" {
		fmt.Println(old)
	}
	// Relative resets are anchored at receipt, but a delegated command may have consumed the remaining window.
	r.Now = time.Now()
	fmt.Println(r.Render(snapshot))
	return nil
}
