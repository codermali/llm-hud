package integration

import (
	"errors"
	"fmt"

	"github.com/codermali/llm-hud/v2/internal/values"
)

type Inspection struct {
	Configured bool
	Detail     string
	Selection  string
	Native     bool
	Recovery   []string
}

func FooterStatus() (string, error) {
	o, e := load("codex-footer", false)
	if e != nil {
		return "", e
	}
	if o.previous != nil && !o.matches(o.previous, false) {
		return "", o.conflict("Codex footer")
	}
	if !validChoice(values.Map(o.settings["tui"])["status_line_provider"]) {
		return "", errors.New("unsupported Codex footer choice")
	}
	mode := choiceName(o.settings)
	if mode == "llm-hud-mcp" {
		if !registered(o.settings) {
			return "", errors.New("missing or disabled LLM HUD MCP registration")
		}
		mode = "LLM HUD MCP"
	}
	state := "no managed change"
	if o.previous != nil {
		state = "restore available"
	}
	return fmt.Sprintf("%s in %s. %s. Profiles may override this selection.", mode, o.config.Path, state), nil
}
func Inspect(id string) Inspection {
	if id == "kimi" {
		return Inspection{Configured: Lookup(id).Executable() != "", Detail: "built-in toolbar; use /usage for quotas"}
	}
	o, e := load(id, false)
	if e != nil {
		return Inspection{Detail: e.Error()}
	}
	s := Inspection{Detail: "not managed"}
	if o.previous != nil {
		s.Recovery = append(s.Recovery, id)
		if o.matches(o.previous, false) {
			s.Configured = true
			s.Detail = "managed settings match"
		} else {
			s.Detail = "managed settings changed"
		}
	}
	switch id {
	case "claude", "agy":
		if s.Configured && !commandAvailable(id, o.previous) {
			s.Configured = false
			s.Detail = "configured launcher unavailable"
		}
		if o.previous == nil && hudCommand.MatchString(values.Text(values.Map(o.settings["statusLine"])["command"])) {
			s.Detail = missingRecord(id).Error()
		}
	case "codex":
		now, _, err := statusLine(o.settings)
		if err != nil {
			return Inspection{Detail: err.Error()}
		}
		s.Native = s.Configured
		if o.previous == nil && hasPrefix(now) {
			s.Detail = missingRecord(id).Error()
		}
		if HasRecords("codex-footer") {
			s.Recovery = append(s.Recovery, "codex-footer")
		}
		s.Selection = choiceName(o.settings)
		switch s.Selection {
		case "llm-hud-mcp":
			if !registered(o.settings) {
				s.Configured = false
				s.Detail = "missing or disabled MCP registration"
			} else if (!hasPrefix(now) && o.previous == nil) || s.Native {
				s.Configured = true
				s.Detail = "LLM HUD MCP selected; check /statusline"
			}
		case "other-mcp":
			s.Configured = false
			s.Detail = "another MCP provider overrides native fields; check /statusline"
		default:
			s.Detail += "; base config only, profiles and project settings may override it"
		}
	}
	return s
}
