package hud

import (
	"strings"
	"testing"
	"time"
)

func TestResetAtDisplayTime(t *testing.T) {
	received := time.Unix(2000000000, 0)
	for _, key := range []string{"remaining_fraction", "remaining_amount"} {
		value := any(0.18)
		if key == "remaining_amount" {
			value = 47
		}
		for _, sec := range []int{0, 1} {
			raw := object{"model": object{"display_name": "Gemini"}, "quota": object{"gemini-5h": object{key: value, "reset_in_seconds": sec}}}
			s := FromPayload("agy", raw, 120, 0, received)
			if len(s.Windows) != 1 {
				t.Fatal(s)
			}
			for _, offset := range []time.Duration{-time.Nanosecond, 0, time.Second} {
				r := Renderer{Style: Default(), Now: received.Add(time.Duration(sec)*time.Second + offset)}
				display := r.Render(s)
				if strings.Contains(display, "pending") != (offset >= 0) {
					t.Fatalf("reset %d offset %s: %s", sec, offset, display)
				}
				if offset >= 0 && (strings.Contains(display, "82%") || strings.Contains(display, "47 left")) {
					t.Fatal(display)
				}
			}
		}
	}
}

func TestEffortSuffixOnlyTrimsLastGroup(t *testing.T) {
	for input, want := range map[string]string{
		"Gemini (Carbon) (High)": "Gemini (Carbon)",
		"Gemini (Carbon)":        "Gemini (Carbon)",
		"Gemini (HIGH)":          "Gemini",
		"Gemini (High) preview":  "Gemini (High) preview",
	} {
		s := FromPayload("agy", object{"model": object{"display_name": input, "effort": "high"}}, 80, 0, time.Now())
		if s.Model != want {
			t.Errorf("%s became %s", input, s.Model)
		}
	}
}

func TestPanelGroupIdentitySurvivesColumnPressure(t *testing.T) {
	r := Renderer{Style: Default()}
	r.Style.Header = []string{"provider", "cwd"}
	r.Style.Density = "text"
	p := payload(t, `{"rateLimitsByLimitId":{"beta":{"limitName":"Team","primary":{"usedPercent":92,"windowDurationMins":300}},"alpha":{"limitName":"Team","primary":{"usedPercent":12,"windowDurationMins":300}}}}`)
	for i := 0; i < 40; i++ {
		groups := Groups(p)
		if len(groups) != 2 || groups[0].GroupID != "alpha" || groups[1].GroupID != "beta" {
			t.Fatal(groups)
		}
		display := r.Panel(groups, strings.Repeat("项", 100), 40)
		blocks := strings.Split(display, "\n\n")
		if len(blocks) != 2 || !strings.Contains(blocks[0], "Team [alpha]") || !strings.Contains(blocks[0], "12% used") || !strings.Contains(blocks[1], "Team [beta]") || !strings.Contains(blocks[1], "92% used") {
			t.Fatal(display)
		}
		for _, line := range strings.Split(display, "\n") {
			if Width(line) > 40 {
				t.Fatal(line)
			}
		}
	}
	r.Style.Header = []string{"cwd"}
	s := r.Panel([]Snapshot{{Model: "Alpha"}, {Model: "Beta"}}, strings.Repeat("x", 100), 20)
	if !strings.Contains(s, "Alpha") || !strings.Contains(s, "Beta") {
		t.Fatal(s)
	}
}
