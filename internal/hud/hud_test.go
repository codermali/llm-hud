package hud

import (
	"strings"
	"testing"
	"time"

	"github.com/codermali/llm-hud/v2/internal/values"
)

func payload(t *testing.T, data string) object {
	t.Helper()
	v, e := values.Decode([]byte(data))
	if e != nil {
		t.Fatal(e)
	}
	return v
}

func TestInformationBeforeBars(t *testing.T) {
	r := Renderer{Style: Default(), Now: time.Unix(1000, 0)}
	s := Snapshot{Provider: "Claude", Windows: []Window{
		{Label: "ctx", Unit: RemainingPercent, Value: 82},
		{Label: "5h", Value: 76, Age: 8 * time.Minute},
		{Label: "7d", Value: 59, Age: 8 * time.Minute},
	}}
	for w := 40; w <= 120; w++ {
		s.Width = w
		out := r.Render(s)
		for _, v := range []string{"82% left", "76% used ·8m", "59% used ·8m"} {
			if !strings.Contains(out, v) {
				t.Fatalf("%d: %s", w, out)
			}
		}
		if w >= 46 && strings.Count(out, "\n") != 1 {
			t.Errorf("expected one metrics line at %d: %s", w, out)
		}
	}
}
func TestFitsNarrowTerminals(t *testing.T) {
	for _, density := range []string{"auto", "text", "compact"} {
		r := Renderer{Style: Default(), Now: time.Unix(1000, 0), Color: true}
		r.Style.Density = density
		for w := 1; w <= 130; w++ {
			for _, id := range []string{"claude", "agy", "codex", "codex-watch"} {
				for _, line := range strings.Split(r.Preview(id, w), "\n") {
					if Width(line) > w {
						t.Fatalf("%s %d %s: %q", density, w, id, line)
					}
				}
			}
		}
	}
}
func TestSafeHeader(t *testing.T) {
	r := Renderer{Style: Default(), Home: `C:\home\dev`}
	got := r.Render(Snapshot{Provider: "Claude", Model: "Demo\n\x1b", Dir: `C:\home\dev\项目`})
	if got != "Claude · Demo · ~/项目" {
		t.Fatal(got)
	}
	if n := Width("项目e\u0301"); n != 5 {
		t.Fatalf("width %d", n)
	}
}
func TestResetCountAndOverage(t *testing.T) {
	r := Renderer{Style: Default(), Now: time.Unix(1000, 0)}
	got := r.Render(Snapshot{Width: 120, Windows: []Window{
		{Label: "5h", Value: 99, Reset: time.Unix(999, 0)},
		{Label: "7d", Value: 42, Unit: RemainingCount},
		{Label: "spend", Value: 123},
	}})
	if strings.Contains(got, "99%") || !strings.Contains(got, "pending") || !strings.Contains(got, "42 left") || !strings.Contains(got, "123% used") {
		t.Fatal(got)
	}
}
func TestAntigravityOwnership(t *testing.T) {
	for _, test := range []struct {
		raw      string
		expected string
	}{
		{`{"disabled":true}`, ""},
		{`{"remaining_fraction":0.15}`, "85% used"},
		{`{"remaining_amount":47}`, "47 left"},
		{`{}`, ""},
	} {
		p := payload(t, `{"model":{"id":"gemini-3-flash","display_name":"Gemini (High)","effort":"high"},"quota":{"gemini-flash-5h":`+test.raw+`,"gemini-5h":{"remaining_fraction":0.4},"gemini-weekly":{"remaining_amount":3}}}`)
		r := Renderer{Style: Default()}
		got := r.Render(FromPayload("agy", p, 120, 0, r.Now))
		if !strings.Contains(got, "Gemini high") || !strings.Contains(got, test.expected) || strings.Contains(got, "60%") || !strings.Contains(got, "3 left") || test.expected == "" && strings.Contains(got, "5h") {
			t.Error(got)
		}
	}
}
func TestCodexQuotaScope(t *testing.T) {
	thread := payload(t, `{"thread":{"usage":{"context":{"used_percentage":18}}},"account":{"rate_limits":[{"limit_id":"other","primary_limit":{"used_percent":73}},{"limit_id":"codex","primary_limit":{"used_percent":120}}]}}`)
	s := CodexSnapshot(thread)
	if len(s.Windows) != 2 || s.Windows[1].Value != 120 || s.Windows[1].Label != "primary" || s.Windows[0].Value != 82 {
		t.Fatal(s)
	}
	g := Groups(payload(t, `{"rateLimits":{"primary":{"usedPercent":50}},"rateLimitsByLimitId":{"codex":{"primary":{"usedPercent":120}},"extra":{"secondary":{"usedPercent":5,"windowDurationMins":300}}}}`))
	if len(g) != 2 || g[0].Model != "extra" || g[1].Windows[0].Value != 100 {
		t.Fatal(g)
	}
}
func TestStyleValidationAndOverride(t *testing.T) {
	for _, raw := range []string{`{"schema":99}`, `{"header":["cwd","cwd"]}`, `{"header":[],"windows":[]}`, `{"color":1}`, `{"colors":{"critical":"brown"}}`, `{"providers":{"kimi":{}}}`, `{"header":[],"header":["cwd"]}`} {
		if _, e := ParseStyles([]byte(raw)); e == nil {
			t.Error(raw)
		}
	}
	st, e := ParseStyles([]byte(`{"color":false,"providers":{"claude":{"header":["model"],"density":"text","windows":["5h","ctx"]}}}`))
	if e != nil {
		t.Fatal(e)
	}
	r := Renderer{Style: st["claude"], Color: true, Now: time.Unix(1000, 0)}
	out := r.Preview("claude", 88)
	if strings.ContainsAny(out, "█\x1b") || strings.Contains(out, "Claude") || strings.Index(out, "ctx") < strings.Index(out, "5h") || strings.Contains(out, "7d") {
		t.Fatal(out)
	}
	if st["agy"].Density != "auto" {
		t.Fatal("override leaked")
	}
}
