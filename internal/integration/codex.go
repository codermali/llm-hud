package integration

import (
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"

	"github.com/codermali/llm-hud/v2/internal/values"
)

const StatusTool = "llm_hud_statusline"

var codexFields = []string{"model-with-reasoning", "current-dir", "five-hour-limit", "weekly-limit", "context-remaining"}
var selection = obj{"server": "llm-hud", "tool": StatusTool}

func stringsOnly(v any) bool {
	a := values.List(v)
	if a == nil {
		return false
	}
	for _, item := range a {
		if _, ok := item.(string); !ok {
			return false
		}
	}
	return true
}
func statusLine(settings obj) ([]any, bool, error) {
	tui := values.Map(settings["tui"])
	if settings["tui"] != nil && tui == nil {
		return nil, false, errors.New("tui must be a table")
	}
	val, present := tui["status_line"]
	if present && !stringsOnly(val) {
		return nil, false, errors.New("tui.status_line must be a string array")
	}
	if !present {
		return []any{}, false, nil
	}
	return values.List(val), true, nil
}

func withFields(prev []any) []any {
	out := make([]any, 0, len(codexFields)+len(prev))
	for _, s := range codexFields {
		out = append(out, s)
	}
	for _, s := range prev {
		if !slices.Contains(codexFields, values.Text(s)) {
			out = append(out, s)
		}
	}
	return out
}
func validCodexRecord(m obj) bool {
	_, ok := m["original_present"].(bool)
	return ok && stringsOnly(m["installed_items"]) && stringsOnly(m["original_items"]) && sameValue(withFields(values.List(m["original_items"])), m["installed_items"])
}
func restoredFields(now []any, m obj) ([]any, bool) {
	installed := values.List(m["installed_items"])
	original := values.List(m["original_items"])
	projection := []any{}
	restored := slices.Clone(original)
	for _, v := range now {
		if slices.Contains(installed, v) {
			projection = append(projection, v)
		} else if !slices.Contains(original, v) {
			restored = append(restored, v)
		}
	}
	return restored, slices.Equal(projection, installed)
}

func matchCodex(config, m obj, original bool) bool {
	now, _, e := statusLine(config)
	if e != nil {
		return false
	}
	if !original {
		_, ok := restoredFields(now, m)
		return ok
	}
	managed := func(items []any) []string {
		var result []string
		for _, v := range items {
			if slices.Contains(codexFields, values.Text(v)) {
				result = append(result, values.Text(v))
			}
		}
		return result
	}
	return slices.Equal(managed(now), managed(values.List(m["original_items"])))
}
func (o *operation) codexPlan(action string) (plan, error) {
	current, present, e := statusLine(o.settings)
	if e != nil {
		return plan{}, e
	}
	orig := current
	prev := o.previous
	if prev != nil {
		var ok bool
		orig, ok = restoredFields(current, prev)
		if !ok {
			if present != prev["original_present"] || !sameValue(current, prev["original_items"]) {
				return plan{}, o.conflict("tui.status_line")
			}
			orig = current
		}
		present = prev["original_present"].(bool)
	}
	p := plan{}
	var desired any = orig
	if action == "install" {
		installed := withFields(orig)
		desired = installed
		p.next = obj{"config_path": o.config.Target, "schema": 1, "original_items": orig, "original_present": present, "installed_items": installed}
		p.detail = "tui.status_line = " + strings.Join(codexFields, ", ")
		if n := len(installed) - len(codexFields); n > 0 {
			p.detail += fmt.Sprintf(" + %d existing item(s)", n)
		}
		if prev == nil && hasPrefix(current) {
			p.detail += ". No previous record; preserving current fields as the new baseline"
		}
		if choice := choiceName(o.settings); choice != "native" {
			p.detail += ". User-level footer: " + choice
		}
	} else if !present && len(orig) == 0 {
		desired = nil
	}
	p.data, e = editTOML(o.config.Data, "tui", "status_line", desired)
	return p, e
}
func hasPrefix(items []any) bool {
	if len(items) < len(codexFields) {
		return false
	}
	for i, s := range codexFields {
		if items[i] != s {
			return false
		}
	}
	return true
}

func choiceName(settings obj) string {
	choice := values.Map(settings["tui"])["status_line_provider"]
	if choice == nil || choice == "default" {
		return "native"
	}
	if values.Map(choice)["tool"] == StatusTool {
		return "llm-hud-mcp"
	}
	return "other-mcp"
}
func validChoice(v any) bool {
	m := values.Map(v)
	return v == nil || v == "default" || len(m) == 2 && values.Text(m["server"]) != "" && values.Text(m["tool"]) != ""
}
func serverPath(m obj) string {
	cmd := values.Text(m["command"])
	args := values.List(m["args"])
	base := strings.ToLower(filepath.Base(cmd))
	if (base == "bash" || base == "bash.exe") && len(args) > 0 {
		cmd = values.Text(args[0])
		args = args[1:]
	}
	if cmd == "" || !sameValue(args, []any{"mcp", "codex"}) {
		return ""
	}
	switch strings.ToLower(filepath.Base(cmd)) {
	case "llm-hud", "llm-hud.exe", "llm-hud.cmd", "llm-hud.bat":
		return cmd
	}
	return ""
}
func registered(settings obj) bool {
	selected := values.Map(values.Map(settings["tui"])["status_line_provider"])
	s := values.Map(values.Map(settings["mcp_servers"])[values.Text(selected["server"])])
	if v, ok := s["enabled"]; ok && v != true {
		return false
	}
	path := serverPath(s)
	if path == "" {
		return false
	}
	_, e := exec.LookPath(path)
	return e == nil
}
func validFooterRecord(m obj) bool {
	_, ok := m["original"]
	if !ok || !validChoice(m["original"]) {
		return false
	}
	if m["installed"] != "default" && !sameValue(m["installed"], selection) {
		return false
	}
	created, ok := m["created_server"]
	if !ok || created == nil {
		return ok
	}
	server := values.Map(created)
	return sameValue(m["installed"], selection) && len(server) == 2 && filepath.IsAbs(serverPath(server))
}
func matchFooter(config, m obj, original bool) bool {
	expected := m["installed"]
	created := m["created_server"]
	if original {
		expected = m["original"]
		created = nil
	}
	choice := values.Map(config["tui"])["status_line_provider"]
	server := values.Map(config["mcp_servers"])["llm-hud"]
	return sameValue(choice, expected) && (m["created_server"] == nil || sameValue(server, created))
}
func (o *operation) footerPlan(action string) (plan, error) {
	choice := values.Map(o.settings["tui"])["status_line_provider"]
	server := values.Map(o.settings["mcp_servers"])["llm-hud"]
	if !validChoice(choice) {
		return plan{}, errors.New("unsupported status_line_provider")
	}
	prev := o.previous
	if prev != nil && !o.matches(prev, false) {
		if !o.matches(prev, true) {
			return plan{}, o.conflict("Codex footer")
		}
		if action == "restore" {
			return plan{data: o.config.Data}, nil
		}
		prev = nil
	}
	original, created := choice, prev["created_server"]
	if prev != nil {
		original = prev["original"]
	}
	if prev == nil && action == "native" && (choice == nil || choice == "default") {
		if o.previous != nil {
			return plan{data: o.config.Data}, nil
		}
		return plan{skip: true, detail: "Already using native items."}, nil
	}
	data := o.config.Data
	var desired any = "default"
	var err error
	if action == "enable" {
		exe := Launcher()
		if !filepath.IsAbs(exe) {
			return plan{}, errors.New("MCP needs an absolute launcher")
		}
		if _, e := exec.LookPath(exe); e != nil {
			return plan{}, e
		}
		requested := obj{"command": exe, "args": []any{"mcp", "codex"}}
		if serverPath(requested) == "" {
			return plan{}, errors.New("the executable must be named llm-hud or llm-hud.exe")
		}
		if server != nil && !sameValue(server, requested) && created == nil {
			return plan{}, o.conflict("existing MCP registration")
		}
		if !sameValue(server, requested) {
			data, err = editTOML(data, "mcp_servers", "llm-hud", requested)
			created = requested
		}
		desired = selection
	} else {
		if action == "restore" {
			desired = original
		}
		if created != nil {
			data, err = editTOML(data, "mcp_servers", "llm-hud", nil)
			created = nil
		}
	}
	if err != nil {
		return plan{}, err
	}
	data, err = editTOML(data, "tui", "status_line_provider", desired)
	if err != nil {
		return plan{}, err
	}
	if action == "restore" || prev != nil && sameValue(desired, original) && created == nil {
		return plan{data: data}, nil
	}
	if prev == nil && sameValue(choice, desired) && created == nil {
		return plan{skip: true, detail: "Already selected. Left manual registration intact."}, nil
	}
	next := obj{"schema": 1, "config_path": o.config.Target, "original": original, "installed": desired, "created_server": created}
	if !validFooterRecord(next) {
		return plan{}, errors.New("invalid Codex footer selection")
	}
	name := "native status line"
	if action == "enable" {
		name = "LLM HUD MCP"
	}
	return plan{data: data, next: next, detail: "Selected " + name + ". Restart Codex. Use llm-hud codex-footer restore to undo."}, nil
}

// Probe support without loading the user's MCP servers.
func ProbeConfig(dir string) error {
	data, e := editTOML(nil, "tui", "status_line_provider", selection)
	if e != nil {
		return e
	}
	return os.WriteFile(filepath.Join(dir, "config.toml"), data, 0600)
}
