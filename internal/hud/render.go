package hud

import (
	"fmt"
	"math"
	"regexp"
	"slices"
	"strings"
	"time"
	"unicode"

	"github.com/rivo/uniseg"
)

type Renderer struct {
	Style Style
	Color bool
	Home  string
	Now   time.Time
}

func clean(s string) string {
	return strings.Map(func(c rune) rune {
		if unicode.IsControl(c) {
			return -1
		}
		return c
	}, s)
}
func compactPath(path, home string) string {
	norm := func(s string) string {
		if strings.HasPrefix(s, `\\`) || len(s) >= 3 && s[1] == ':' {
			return strings.ReplaceAll(s, `\`, "/")
		}
		return s
	}
	path = norm(path)
	home = strings.TrimSuffix(norm(home), "/")
	if home != "" && len(path) >= len(home) && (path[:len(home)] == home || len(home) > 1 && home[1] == ':' && strings.EqualFold(path[:len(home)], home)) {
		rest := path[len(home):]
		if rest == "" || strings.HasPrefix(rest, "/") {
			return "~" + rest
		}
	}
	return path
}

var ansiRE = regexp.MustCompile("\x1b\\[[0-9;]*m")

func Width(s string) int {
	if strings.Contains(s, "\x1b") {
		s = ansiRE.ReplaceAllString(s, "")
	}
	return uniseg.StringWidth(s)
}
func trimLeft(s string, width int) string {
	if width < 1 {
		return ""
	}
	size := Width(s)
	if size <= width {
		return s
	}
	g := uniseg.NewGraphemes(s)
	for g.Next() {
		size -= g.Width()
		if size < width {
			_, end := g.Positions()
			return "…" + s[end:]
		}
	}
	return "…"
}

func (r Renderer) paint(s, tone string) string {
	if !r.Color || !r.Style.Color || s == "" {
		return s
	}
	code := tones[tone]
	if code == "" {
		return s
	}
	return "\x1b[" + code + "m" + s + "\x1b[0m"
}
func (r Renderer) header(s Snapshot, width int) string {
	var fields []string
	reserved := 0
	if s.GroupID != "" {
		reserved = Width(clean(s.Model)) + 3
	}
	for _, k := range r.Style.Header {
		var part, tone string
		switch k {
		case "provider":
			part = s.Provider
			tone = r.Style.Palette["accent"]
		case "model":
			reserved = 0
			part = s.Model
			if part != "" && r.Style.Effort && s.Effort != "" {
				part += " " + s.Effort
			}
		case "cwd":
			part = compactPath(s.Dir, r.Home)
			tone = "status-metadata"
		}
		part = clean(part)
		if part == "" {
			continue
		}
		gap := 0
		if len(fields) > 0 {
			gap = 3
		}
		budget := width - gap - reserved
		if budget <= 0 {
			continue
		}
		val := trimLeft(part, budget)
		fields = append(fields, r.paint(val, tone))
		width -= gap + Width(val)
	}
	return strings.Join(fields, " · ")
}
func (r Renderer) visible(ws []Window) []Window {
	if r.Style.Windows == nil {
		return ws
	}
	var result []Window
	for _, wanted := range r.Style.Windows {
		for _, w := range ws {
			key := w.Label
			if !slices.Contains(windowLabels, key) {
				key = "other"
			}
			if key == wanted {
				result = append(result, w)
			}
		}
	}
	return result
}
func ageText(d time.Duration) string {
	if d < time.Hour {
		return fmt.Sprintf("·%dm", int(d.Minutes()))
	}
	if d < 24*time.Hour {
		return fmt.Sprintf("·%dh", int(d.Hours()))
	}
	return fmt.Sprintf("·%dd", int(d.Hours()/24))
}
func (r Renderer) reset(w Window) string {
	if !r.Style.Reset || w.Reset.IsZero() {
		return ""
	}
	if !r.Now.Before(w.Reset) {
		return "pending"
	}
	format := "Mon 15:04"
	if w.Label == "5h" {
		format = "15:04"
	}
	return w.Reset.Local().Format(format)
}

func (r Renderer) segment(w Window, cells int, reset bool) (string, string) {
	missing := w.Missing || (!w.Reset.IsZero() && !r.Now.Before(w.Reset))
	aged := w.Age >= 2*time.Minute
	tone := "status-metadata"
	value := "--"
	if !missing {
		if w.Unit == RemainingCount {
			value = fmt.Sprintf("%.0f left", w.Value)
		} else {
			n := math.RoundToEven(w.Value)
			if w.Value >= 99.5 && w.Value <= 100 {
				n = 100
			}
			dir := "used"
			risk := n
			if w.Unit == RemainingPercent {
				dir = "left"
				risk = 100 - n
			}
			value = fmt.Sprintf("%.0f%% %s", n, dir)
			if !aged {
				key := "normal"
				if risk > 70 {
					key = "critical"
				} else if risk > 40 {
					key = "warning"
				}
				tone = r.Style.Palette[key]
			}
			if aged && r.Style.Age {
				value += " " + ageText(w.Age)
			}
		}
	}
	parts := []string{w.Label}
	if cells > 0 && w.Unit != RemainingCount {
		filled := 0
		if !missing {
			filled = int(math.Round(bounded(w.Value) * float64(cells) / 100))
		}
		parts = append(parts, r.paint(strings.Repeat("█", filled), tone)+r.paint(strings.Repeat("░", cells-filled), "status-metadata"))
	}
	parts = append(parts, r.paint(value, tone))
	if t := r.reset(w); reset && t != "" {
		parts = append(parts, r.paint("↻ "+t, "status-metadata"))
	}
	return strings.Join(parts, " "), tone
}

// Remove decoration before dropping the direction or the observation age.
// Fit whole metrics, never a prefix of a number.
func (r Renderer) Render(s Snapshot) string {
	width := s.Width
	if width < 1 {
		width = 120
	}
	var rows []string
	if header := r.header(s, width); header != "" {
		rows = append(rows, header)
	}
	ws := r.visible(s.Windows)
	if len(ws) == 0 && len(rows) == 0 {
		return strings.Repeat("-", min(2, width))
	}
	if len(ws) == 0 {
		return strings.Join(rows, "\n")
	}
	cells := map[string]int{"auto": 10, "compact": 5, "text": 0}[r.Style.Density]
	row := func(n int, reset bool) string {
		parts := make([]string, len(ws))
		for i, w := range ws {
			parts[i], _ = r.segment(w, n, reset)
		}
		return strings.Join(parts, "  ")
	}
	full := row(cells, r.Style.Reset)
	if Width(full) <= width {
		return strings.Join(append(rows, full), "\n")
	}
	// Each non-counted bar consumes exactly n cells plus its separating space.
	plain := row(0, false)
	space := width - Width(plain)
	if space >= 0 {
		bars := 0
		for _, w := range ws {
			if w.Unit != RemainingCount {
				bars++
			}
		}
		if bars > 0 {
			cells = min(cells, space/bars-1)
		}
		if cells >= 3 {
			plain = row(cells, false)
		}
		return strings.Join(append(rows, plain), "\n")
	}
	line := ""
	for _, w := range ws {
		segment, _ := r.segment(w, 0, false)
		if Width(segment) > width {
			segment = trimLeft(w.Label+" --", width)
		}
		if line != "" && Width(line)+2+Width(segment) > width {
			rows = append(rows, line)
			line = ""
		}
		if line != "" {
			line += "  "
		}
		line += segment
	}
	return strings.Join(append(rows, line), "\n")
}

// Prefer the transport key over a mutable display name when two groups
// collide. Reserve the full label before spending the remaining width on cwd.
func panelLabels(groups []Snapshot, width int) []string {
	labels := make([]string, len(groups))
	counts := map[string]int{}
	for i, s := range groups {
		labels[i] = first(clean(s.Model), clean(s.GroupID), "codex")
		counts[strings.ToLower(labels[i])]++
	}
	used := map[string]bool{}
	for i, s := range groups {
		label := labels[i]
		if counts[strings.ToLower(label)] > 1 && clean(s.GroupID) != "" {
			label += " [" + clean(s.GroupID) + "]"
		}
		if Width(label) > width || used[strings.ToLower(label)] {
			label = trimLeft(label+fmt.Sprintf(" #%d", i+1), width)
		}
		labels[i] = label
		used[strings.ToLower(label)] = true
	}
	return labels
}

func (r Renderer) Panel(groups []Snapshot, cwd string, width int) string {
	if width < 1 {
		width = 120
	}
	var labels []string
	if len(groups) > 1 {
		if !slices.Contains(r.Style.Header, "model") {
			r.Style.Header = append(slices.Clone(r.Style.Header), "model")
		}
		labels = panelLabels(groups, width)
	}
	var blocks []string
	for i, s := range groups {
		s.Width = width
		if i == 0 {
			s.Dir = cwd
		}
		if labels != nil {
			s.Model = labels[i]
			s.GroupID = first(s.GroupID, "codex")
		} else {
			s.GroupID = ""
		}
		blocks = append(blocks, r.Render(s))
	}
	return strings.Join(blocks, "\n\n")
}

type Label struct{ Text, Tone string }

func (r Renderer) Footer(state object, width int) [][]Label {
	r.Color = false
	s := CodexSnapshot(state)
	header := r.header(s, min(width, 64))
	ws := r.visible(s.Windows)
	var items, details []Label
	if header != "" || len(ws) == 0 {
		details = append(details, Label{first(header, "--"), r.Style.Palette["accent"]})
	}
	for _, w := range ws {
		cells := 5
		if r.Style.Density == "text" {
			cells = 0
		}
		label, tone := r.segment(w, cells, false)
		if Width(label) > width {
			label, tone = r.segment(w, 0, false)
		}
		items = append(items, Label{label, tone})
		if t := r.reset(w); t != "" {
			details = append(details, Label{w.Label + " ↻ " + t, "status-metadata"})
		}
	}
	var rows [][]Label
	if len(items) > 0 {
		rows = append(rows, items)
	}
	if len(details) > 0 {
		rows = append(rows, details)
	}
	return rows
}

func (r Renderer) Tree(state object) object {
	rows := r.Footer(state, 64)
	text := func(v Label) object {
		props := object{"preserveWhitespace": true}
		if r.Color && r.Style.Color {
			props["color"] = v.Tone
		}
		return object{"type": "text", "props": props, "children": []string{v.Text}}
	}
	if len(rows) == 1 && len(rows[0]) == 1 {
		return text(rows[0][0])
	}
	var children []object
	for _, row := range rows {
		var labels []object
		for _, part := range row {
			labels = append(labels, text(part))
		}
		children = append(children, object{"type": "row", "props": object{"gap": 2, "rowGap": 0, "wrap": "wrap"}, "children": labels})
	}
	return object{"type": "col", "props": object{"gap": 0}, "children": children}
}
