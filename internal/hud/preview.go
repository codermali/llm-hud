package hud

import (
	"strings"
	"time"
)

// Preview never reads provider state or starts a client or delegated command.
func (r Renderer) Preview(id string, width int) string {
	soon, later := r.Now.Add(2*time.Hour).Unix(), r.Now.Add(72*time.Hour).Unix()
	ctx := object{"remaining_percentage": 82}
	cwd := "projects/llm-hud"
	sample := object{"cwd": cwd, "effort": object{"level": "high"}, "context_window": ctx}
	switch id {
	case "claude":
		sample["model"] = object{"display_name": "Opus"}
		sample["rate_limits"] = object{
			"five_hour":   object{"used_percentage": 24, "resets_at": soon},
			"seven_day":   object{"used_percentage": 76, "resets_at": later},
			"spend_limit": object{"used_percentage": 54},
		}
	case "agy":
		sample["model"] = object{"display_name": "Gemini"}
		sample["quota"] = object{
			"gemini-5h":     object{"remaining_fraction": 0.58, "reset_in_seconds": 7200},
			"gemini-weekly": object{"remaining_amount": 47, "reset_in_seconds": 259200},
		}
	case "codex-watch":
		limits := object{"rateLimits": object{
			"primary":   object{"usedPercent": 24, "windowDurationMins": 300, "resetsAt": soon},
			"secondary": object{"usedPercent": 76, "windowDurationMins": 10080, "resetsAt": later},
		}}
		return r.Panel(Groups(limits), cwd, width)
	case "codex":
		state := object{
			"thread": object{"model": object{"display_name": "GPT", "reasoning_level": "high"}, "workspace": object{"cwd": cwd}, "usage": object{"context": ctx}},
			"account": object{"rate_limits": []any{object{
				"limit_id":        "codex",
				"primary_limit":   object{"used_percent": 24, "window_minutes": 300, "resets_at": soon},
				"secondary_limit": object{"used_percent": 76, "window_minutes": 10080, "resets_at": later},
			}}},
		}
		var lines []string
		for _, row := range r.Footer(state, width) {
			line := ""
			for _, v := range row {
				if Width(v.Text) > width {
					v.Text = strings.Repeat("-", min(2, width))
				}
				if line != "" && Width(line)+2+Width(v.Text) > width {
					lines = append(lines, line)
					line = ""
				}
				if line != "" {
					line += "  "
				}
				line += r.paint(v.Text, v.Tone)
			}
			lines = append(lines, line)
		}
		return strings.Join(lines, "\n")
	}
	return r.Render(FromPayload(id, sample, width, 0, r.Now))
}
