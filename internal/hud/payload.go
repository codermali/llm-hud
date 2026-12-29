package hud

import (
	"fmt"
	"math"
	"regexp"
	"slices"
	"sort"
	"strconv"
	"strings"
	"time"

	"github.com/codermali/llm-hud/v2/internal/values"
)

type Snapshot struct {
	Provider, Model, Effort, Dir string
	GroupID                      string
	Windows                      []Window
	Width                        int
}
type Unit int

const (
	UsedPercent Unit = iota
	RemainingPercent
	RemainingCount
)

type Window struct {
	Label   string
	Unit    Unit
	Value   float64
	Missing bool
	Reset   time.Time
	Age     time.Duration
}

func bounded(v float64) float64 { return max(0, min(v, 100)) }
func epoch(x any) time.Time {
	n, ok := values.Num(x)
	if !ok || n < -62135596800 || n > 253402300799 {
		return time.Time{}
	}
	whole, frac := math.Modf(n)
	return time.Unix(int64(whole), int64(frac*1e9))
}
func context(ctx object, agy bool) []Window {
	size, ok := values.Num(ctx["context_window_size"])
	if agy && ok && size <= 0 {
		return nil
	}
	remaining, r := values.Num(ctx["remaining_percentage"])
	used, u := values.Num(ctx["used_percentage"])
	if !r && !u || agy && u && r && used == 0 && remaining == 0 {
		return nil
	}
	if !r {
		remaining = 100 - used
	}
	return []Window{{Label: "ctx", Unit: RemainingPercent, Value: bounded(remaining)}}
}
func text(v any) string { return strings.TrimSpace(values.Text(v)) }
func first(ss ...string) string {
	for _, s := range ss {
		if s != "" {
			return s
		}
	}
	return ""
}

func FromPayload(id string, p object, width, padding int, now time.Time) Snapshot {
	agy := id == "agy"
	model := values.Map(p["model"])
	s := Snapshot{Provider: "Claude", Model: text(model["display_name"]), Effort: text(values.Map(p["effort"])["level"]), Dir: first(text(values.Map(p["workspace"])["current_dir"]), text(p["cwd"])), Windows: context(values.Map(p["context_window"]), agy)}
	if width <= 0 {
		width, _ = values.Int(values.Map(p["terminal"])["columns"])
	}
	if agy {
		s.Provider = "Antigravity"
		s.Model = first(s.Model, text(model["id"]))
		s.Effort = first(text(model["effort"]), s.Effort)
		if i := strings.LastIndex(s.Model, " ("); i > 0 && s.Effort != "" && strings.HasSuffix(s.Model, ")") {
			suffix := strings.ToLower(strings.TrimSpace(s.Model[i+2 : len(s.Model)-1]))
			if strings.EqualFold(suffix, s.Effort) || strings.EqualFold(s.Effort, "xhigh") && (suffix == "extra" || suffix == "extra high") {
				s.Model = strings.TrimSpace(s.Model[:i])
			}
		}
		if n, _ := values.Int(p["terminal_width"]); n > 0 {
			width = n
		}
		s.Windows = append(s.Windows, agyWindows(model, values.Map(p["quota"]), now)...)
	} else {
		if width > 0 {
			width = max(1, width-4-2*min(max(padding, 0), width/2))
		}
		limits := values.Map(p["rate_limits"])
		for _, pair := range [][2]string{{"five_hour", "5h"}, {"seven_day", "7d"}, {"spend_limit", "spend"}} {
			row := values.Map(limits[pair[0]])
			if row == nil {
				continue
			}
			n, ok := values.Num(row["used_percentage"])
			if pair[1] != "spend" {
				n = bounded(n)
			}
			s.Windows = append(s.Windows, Window{Label: pair[1], Value: max(n, 0), Missing: !ok, Reset: epoch(row["resets_at"])})
		}
	}
	s.Width = width
	return s
}

var tokenRE = regexp.MustCompile(`[a-z0-9]+`)

func tokens(input string) map[string]bool {
	m := map[string]bool{}
	for _, k := range tokenRE.FindAllString(strings.ToLower(input), -1) {
		m[k] = true
	}
	return m
}
func intersects(set map[string]bool, words string) bool {
	for _, w := range strings.Fields(words) {
		if set[w] {
			return true
		}
	}
	return false
}
func bucket(key string) (string, string) {
	key = strings.ToLower(strings.TrimSpace(key))
	for _, p := range [][2]string{{"-5h", "5h"}, {"_5h", "5h"}, {"-five-hour", "5h"}, {"_five_hour", "5h"}, {"-weekly", "7d"}, {"_weekly", "7d"}, {"-7d", "7d"}, {"_7d", "7d"}, {"-seven-day", "7d"}, {"_seven_day", "7d"}} {
		if key == p[0][1:] {
			return "", p[1]
		}
		if len(key) > len(p[0]) && strings.HasSuffix(key, p[0]) {
			return strings.TrimSuffix(key, p[0]), p[1]
		}
	}
	return "", ""
}

func agyWindow(label string, raw object, now time.Time) (Window, bool) {
	w := Window{Label: label}
	if raw == nil || raw["disabled"] == true {
		return w, false
	}
	w.Reset, _ = time.Parse(time.RFC3339Nano, strings.Replace(text(raw["reset_time"]), " ", "T", 1))
	if w.Reset.IsZero() {
		if secs, ok := values.Num(raw["reset_in_seconds"]); ok && secs >= 0 && secs < 9e9 {
			w.Reset = now.Add(time.Duration(secs * 1e9))
		}
	}
	if f, ok := values.Num(raw["remaining_fraction"]); ok {
		w.Value = bounded((1 - f) * 100)
		return w, true
	}
	if n, ok := values.Num(raw["remaining_amount"]); ok && n >= 0 && n == math.Trunc(n) {
		w.Value = n
		w.Unit = RemainingCount
		return w, true
	}
	return w, false
}
func ValidAgyBucket(entry object, now time.Time) bool {
	_, label := bucket(text(entry["id"]))
	_, ok := agyWindow(label, entry, now)
	return label != "" && ok
}

// Resolve ownership first. A disabled or ambiguous specific bucket masks
// the parent for this period, even if the parent has a usable value.
func agyWindows(model, quota object, now time.Time) []Window {
	parts := tokens(text(model["id"]) + " " + text(model["display_name"]))
	family := ""
	if intersects(parts, "gemini orchestrator carbon neon hydrogen argon") {
		family = "gemini"
	}
	if intersects(parts, "claude gpt 3p anthropic openai opus sonnet haiku o1 o3 o4") {
		if family != "" {
			return nil
		}
		family = "3p"
	}
	if family != "" {
		parts[family] = true
	}
	type candidate struct {
		rank int
		raw  object
	}
	best := map[string]candidate{}
nextBucket:
	for name, raw := range quota {
		group, label := bucket(name)
		if label == "" {
			continue
		}
		priority := 0
		if group != "" {
			priority = 1
			if group != family {
				keys := tokens(group)
				if len(keys) == 0 {
					continue
				}
				for k := range keys {
					if !parts[k] {
						continue nextBucket
					}
				}
				priority += len(keys)
			}
		}
		prev, ok := best[label]
		if !ok || priority > prev.rank {
			best[label] = candidate{priority, values.Map(raw)}
		} else if priority == prev.rank {
			best[label] = candidate{priority, nil}
		}
	}
	var ws []Window
	for _, k := range []string{"5h", "7d"} {
		if w, ok := agyWindow(k, best[k].raw, now); ok {
			ws = append(ws, w)
		}
	}
	return ws
}

func durationLabel(minutes float64) string {
	for _, unit := range []struct {
		scale  float64
		suffix string
	}{{1440, "d"}, {60, "h"}, {1, "m"}} {
		if math.Mod(minutes, unit.scale) == 0 {
			return fmt.Sprintf("%.0f%s", minutes/unit.scale, unit.suffix)
		}
	}
	return strconv.FormatFloat(minutes, 'g', -1, 64) + "m"
}
func codexWindows(group object, mcp bool) []Window {
	used, duration, reset, suffix := "usedPercent", "windowDurationMins", "resetsAt", ""
	if mcp {
		used, duration, reset, suffix = "used_percent", "window_minutes", "resets_at", "_limit"
	}
	type item struct {
		minutes float64
		w       Window
	}
	var items []item
	for _, role := range []string{"primary", "secondary"} {
		e := values.Map(group[role+suffix])
		n, ok := values.Num(e[used])
		if !ok {
			continue
		}
		if !mcp {
			n = bounded(n)
		}
		label := role
		minutes := math.Inf(1)
		if e[duration] != nil {
			minutes, ok = values.Num(e[duration])
			if !ok || minutes <= 0 {
				continue
			}
			label = durationLabel(minutes)
		}
		items = append(items, item{minutes, Window{Label: label, Value: max(n, 0), Reset: epoch(e[reset])}})
	}
	sort.SliceStable(items, func(i, j int) bool { return items[i].minutes < items[j].minutes })
	var ws []Window
	for _, i := range items {
		ws = append(ws, i.w)
	}
	return ws
}
func CodexSnapshot(state object) Snapshot {
	thread := values.Map(state["thread"])
	model := values.Map(thread["model"])
	s := Snapshot{Provider: "Codex", Model: first(text(model["display_name"]), text(model["id"])), Dir: text(values.Map(thread["workspace"])["cwd"]), Effort: text(model["reasoning_level"]), Windows: context(values.Map(values.Map(thread["usage"])["context"]), false)}
	var match object
	for _, raw := range values.List(values.Map(state["account"])["rate_limits"]) {
		g := values.Map(raw)
		if g["limit_id"] == "codex" {
			if match != nil {
				return s
			}
			match = g
		}
	}
	s.Windows = append(s.Windows, codexWindows(match, true)...)
	return s
}

func Groups(p object) []Snapshot {
	groups := object{}
	for k, v := range values.Map(p["rateLimitsByLimitId"]) {
		groups[k] = v
	}
	if legacy := values.Map(p["rateLimits"]); legacy != nil {
		id := first(text(legacy["limitId"]), "codex")
		if _, ok := groups[id]; !ok {
			groups[id] = legacy
		}
	}
	type row struct {
		s    Snapshot
		five bool
		name string
	}
	var sorted []row
	for key, raw := range groups {
		g := values.Map(raw)
		ws := codexWindows(g, false)
		if len(ws) == 0 {
			continue
		}
		name := text(g["limitName"])
		id := first(text(g["limitId"]), key)
		if name == "" && id != "codex" {
			name = id
		}
		sorted = append(sorted, row{Snapshot{Provider: "Codex", Model: name, Windows: ws, GroupID: key}, slices.ContainsFunc(ws, func(w Window) bool { return w.Label == "5h" }), strings.ToLower(first(name, id))})
	}
	sort.Slice(sorted, func(i, j int) bool {
		a, b := sorted[i], sorted[j]
		if a.five != b.five {
			return a.five
		}
		if a.name != b.name {
			return a.name < b.name
		}
		return a.s.GroupID < b.s.GroupID
	})
	var result []Snapshot
	for _, r := range sorted {
		result = append(result, r.s)
	}
	return result
}
