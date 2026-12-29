package integration

import (
	"errors"
	"fmt"
	"maps"
	"path/filepath"
	"regexp"
	"runtime"
	"strings"

	"github.com/codermali/llm-hud/v2/internal/store"
	"github.com/codermali/llm-hud/v2/internal/values"
)

var simplePath = regexp.MustCompile(`^[a-zA-Z0-9_./:@%+=,-]+$`)

// Match the POSIX shell quoting used by the 1.x Python launcher (shlex.quote).
func quotePath(path string) string {
	if simplePath.MatchString(path) {
		return path
	}
	return "'" + strings.ReplaceAll(path, "'", `'"'"'`) + "'"
}

func renderCommand(id string) (string, error) {
	path := Launcher()
	if path == "" || strings.ContainsAny(path, "\r\n\x00") {
		return "", errors.New("invalid HUD executable path")
	}
	if runtime.GOOS == "windows" && id == "agy" {
		if strings.ContainsAny(path, `%!"`) {
			return "", errors.New("unsafe path for cmd.exe")
		}
		path = `call "` + path + `"`
	} else {
		path = quotePath(filepath.ToSlash(path))
	}
	return path + " render " + id, nil
}

func installedLine(raw obj) obj {
	if v := values.Map(raw["installed_status_line"]); v != nil {
		return v
	}
	line := maps.Clone(values.Map(raw["original_status_line"]))
	if line == nil {
		line = obj{}
	}
	line["type"] = "command"
	line["command"] = raw["installed_command"]
	delete(line, "refreshInterval")
	return line
}
func validCommandRecord(id string, m obj) bool {
	_, flag := m["original_present"].(bool)
	_, original := m["original_status_line"]
	cmd := values.Text(m["installed_command"])
	if !flag || !original || !strings.HasSuffix(cmd, " render "+id) || strings.ContainsAny(cmd, "\r\n") {
		return false
	}
	v, _ := values.Int(m["schema"])
	if !(id == "claude" && v == 1) && values.Map(m["installed_status_line"]) == nil {
		return false
	}
	line := installedLine(m)
	return line["command"] == cmd && (line["type"] == "command" || id == "agy" && line["type"] == nil)
}
func canonicalLine(id string, v any) any {
	if id != "agy" || values.Map(v) == nil {
		return v
	}
	m := maps.Clone(values.Map(v))
	if m["type"] == "command" {
		delete(m, "type")
	}
	if m["enabled"] == true {
		delete(m, "enabled")
	}
	if m["stack_with_default"] == false {
		delete(m, "stack_with_default")
	}
	if n, ok := values.Int(m["padding"]); ok && n == 0 {
		delete(m, "padding")
	}
	return m
}
func matchCommand(id string, settings, record obj, original bool) bool {
	current, present := settings["statusLine"]
	var expected any = installedLine(record)
	if original {
		if record["original_present"] != present {
			return false
		}
		expected = record["original_status_line"]
	} else if !present {
		return false
	}
	return sameValue(canonicalLine(id, current), canonicalLine(id, expected))
}

func delegated(id string, m obj) string {
	original := values.Map(m["original_status_line"])
	command := values.Text(original["command"])
	if (id == "agy" && original["enabled"] == false) || isHUDCommand(command) || command == m["installed_command"] {
		return ""
	}
	return command
}

// A broken, foreign, or newer recovery record must not take down rendering.
func RenderSettings(id string) (int, string) {
	if checkPaths(id) != nil {
		return 0, ""
	}
	f, e := store.Read(records(id, ".json"), true)
	if e != nil || !f.Exists {
		return 0, ""
	}
	record, e := readRecord(f)
	if e != nil {
		return 0, ""
	}
	target, e := store.Target(configPath(id))
	if e != nil || validate(id, record, target) != nil {
		return 0, ""
	}
	padding, _ := values.Int(installedLine(record)["padding"])
	return padding, delegated(id, record)
}

func (o *operation) commandPlan(action string) (plan, error) {
	prev := o.previous
	original, present := o.settings["statusLine"]
	current := values.Map(original)
	if prev != nil {
		if !o.matches(prev, false) && !o.matches(prev, true) {
			return plan{}, o.conflict("statusLine")
		}
		present = prev["original_present"].(bool)
		original = prev["original_status_line"]
	}
	if action == "uninstall" {
		if o.matches(prev, true) {
			return plan{data: o.config.Data}, nil
		}
		if present {
			o.settings["statusLine"] = original
		} else {
			delete(o.settings, "statusLine")
		}
		data, e := store.JSON(o.settings)
		return plan{data: data}, e
	}
	cmd, e := renderCommand(o.id)
	if e != nil {
		return plan{}, e
	}
	if prev == nil && current != nil && isHUDCommand(values.Text(current["command"])) {
		return plan{}, errors.New("found a HUD command without its recovery record; locate the original backup before reconfiguring")
	}
	line := obj{}
	detail := "statusLine.command = " + cmd
	schema := 1
	if o.id == "claude" {
		schema = 2
		maps.Copy(line, current)
		if _, ok := line["refreshInterval"]; !ok {
			line["refreshInterval"] = 30
			detail += ", refreshInterval = 30"
		}
	} else {
		if n, ok := values.Int(current["padding"]); ok && n > 0 {
			line["padding"] = current["padding"]
		}
		if current["enabled"] == false {
			detail += ", enable custom status line"
		}
		if current["stack_with_default"] == true {
			detail += ", replace built-in status line"
		}
	}
	line["type"] = "command"
	line["command"] = cmd
	next := obj{"schema": schema, "settings_path": o.config.Target, "original_present": present, "original_status_line": original, "installed_command": cmd, "installed_status_line": line}
	if !commandAvailable(o.id, next) {
		return plan{}, errors.New("HUD launcher is not executable")
	}
	if present {
		detail += ", preserve original statusLine for recovery"
	}
	if delegated(o.id, next) != "" {
		detail += ", existing command will also receive the session input"
	}
	data := o.config.Data
	if !matchCommand(o.id, o.settings, next, false) {
		o.settings["statusLine"] = line
		data, e = store.JSON(o.settings)
	}
	return plan{data: data, next: next, detail: detail}, e
}
func missingRecord(id string) error {
	return fmt.Errorf("%s recovery record missing; original values unknown, locate your backup", id)
}
