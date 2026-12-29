package integration

import (
	"errors"
	"maps"
	"strings"

	"github.com/codermali/llm-hud/v2/internal/store"
	"github.com/codermali/llm-hud/v2/internal/values"
)

var surfaces = []string{"tui", "lite"}
var segments = []string{"usage", "credits", "sessionCredits"}

func flags(v any) bool {
	m := values.Map(v)
	if m == nil {
		return false
	}
	for _, val := range m {
		if _, ok := val.(bool); !ok {
			return false
		}
	}
	return true
}
func validKiroRecord(record obj) bool {
	for _, key := range surfaces {
		row := values.Map(values.Map(record["surfaces"])[key])
		if _, ok := row["original_present"].(bool); !ok || !flags(row["original_segments"]) || !flags(row["installed_segments"]) {
			return false
		}
		for _, segment := range segments {
			// 2.0.0 could copy *unmanaged* additions to an absent original.
			// Only that recoverable shape may be normalized on a subsequent install.
			if _, had := values.Map(row["original_segments"])[segment]; had && row["original_present"] == false {
				return false
			}
			if values.Map(row["installed_segments"])[segment] != true {
				return false
			}
		}
	}
	return true
}
func matchKiro(cfg, record obj, original bool) bool {
	for _, key := range surfaces {
		row := values.Map(values.Map(record["surfaces"])[key])
		now := values.Map(cfg["chat.statusLine."+key])
		want := values.Map(row["installed_segments"])
		if original {
			want = values.Map(row["original_segments"])
		}
		for _, s := range segments {
			if now[s] != want[s] {
				return false
			}
		}
	}
	return true
}
func validateKiroSettings(cfg obj) error {
	for _, key := range surfaces {
		field := "chat.statusLine." + key
		if v, present := cfg[field]; present && !flags(v) {
			return errors.New(field + " must contain boolean flags")
		}
	}
	return nil
}
func (o *operation) kiroPlan(action string) (plan, error) {
	if err := validateKiroSettings(o.settings); err != nil {
		return plan{}, err
	}
	prev := o.previous
	if prev != nil && !o.matches(prev, false) && !o.matches(prev, true) {
		return plan{}, o.conflict("Kiro usage switches")
	}
	saved := obj{}
	changed := false
	var fields []string
	for _, key := range surfaces {
		field := "chat.statusLine." + key
		raw, present := o.settings[field]
		// Keep the true pre-install snapshot independent of the live, unowned flags.
		now := values.Map(raw)
		orig := obj{}
		wasPresent := present
		if prev != nil {
			row := values.Map(values.Map(prev["surfaces"])[key])
			wasPresent = row["original_present"].(bool)
			if wasPresent {
				maps.Copy(orig, values.Map(row["original_segments"]))
			}
		} else {
			maps.Copy(orig, now)
		}
		next := obj{}
		maps.Copy(next, now)
		for _, k := range segments {
			if action == "install" {
				if now[k] != true {
					fields = append(fields, field+"."+k)
				}
				next[k] = true
			} else if v, ok := orig[k]; ok {
				next[k] = v
			} else {
				delete(next, k)
			}
		}
		if action == "uninstall" && !wasPresent && len(next) == 0 {
			delete(o.settings, field)
			changed = changed || present
		} else {
			if !sameValue(now, next) {
				changed = true
			}
			o.settings[field] = next
		}
		saved[key] = obj{"original_present": wasPresent, "original_segments": orig, "installed_segments": next}
	}
	p := plan{data: o.config.Data}
	if action == "install" {
		p.next = obj{"schema": 1, "config_path": o.config.Target, "surfaces": saved}
		p.detail = "chat.statusLine already enabled"
		if len(fields) > 0 {
			p.detail = "enable " + strings.Join(fields, ", ")
		}
	}
	var e error
	if changed {
		p.data, e = store.JSON(o.settings)
	}
	return p, e
}
