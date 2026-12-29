package integration

import (
	"errors"
	"fmt"
	"maps"
	"os"

	"github.com/codermali/llm-hud/v2/internal/store"
	"github.com/codermali/llm-hud/v2/internal/values"
)

type Inspection struct {
	Configured bool
	Detail     string
	Selection  string
	Native     bool
	Recovery   []string
	Records    map[string]RecordStatus
	Issue      string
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

// A nil fact means it was not possible to establish it from this snapshot.
// These fields are allowlisted for the public JSON report.
type RecordStatus struct {
	Present    *bool  `json:"present"`
	Readable   *bool  `json:"readable"`
	Matches    *bool  `json:"matches"`
	Restorable *bool  `json:"restorable"`
	Pending    *bool  `json:"pending"`
	Reason     string `json:"reason"`
}

func fact(b bool) *bool { return &b }
func exists(path string) *bool {
	_, e := os.Lstat(path)
	if os.IsNotExist(e) {
		return fact(false)
	}
	if e != nil {
		return nil
	}
	return fact(true)
}
func yes(b *bool) bool { return b != nil && *b }

// Read each Codex record independently. The write path intentionally blocks
// both integrations on some failures, but diagnostics must retain the facts
// about the other integration.
func inspectRecord(id string, base *operation) (RecordStatus, obj) {
	if checkPaths(id) != nil {
		return RecordStatus{Reason: "invalid_path"}, nil
	}
	status := RecordStatus{
		Present: exists(records(id, ".json")),
		Pending: exists(records(id, ".journal.json")),
	}
	if status.Present == nil || status.Pending == nil {
		status.Reason = "unreadable"
		return status, nil
	}
	if !yes(status.Present) {
		status.Reason = "absent"
		status.Restorable = fact(false)
		if yes(status.Pending) {
			status.Reason = "pending"
		}
		return status, nil
	}
	f, m, e := readStateForInspection(id, base)
	if e == nil && m == nil {
		return RecordStatus{Reason: "unreadable"}, nil
	}
	status.Readable = fact(e == nil)
	if e != nil {
		status.Reason = "invalid_record"
		status.Restorable = fact(false)
		return status, nil
	}
	if base == nil {
		status.Reason = "invalid_config"
		return status, m
	}
	o := *base
	o.id = id
	o.state = f
	o.previous = m
	o.settings = maps.Clone(base.settings)
	status.Matches = fact(o.matches(m, false))
	status.Restorable = fact(false)
	if yes(status.Pending) {
		status.Reason = "pending"
		return status, m
	}
	action := "uninstall"
	if id == "codex-footer" {
		action = "restore"
	}
	plan, err := o.prepare(action)
	if err == nil {
		_, err = o.preflight(plan)
	}
	if err != nil {
		status.Reason = "blocked"
		if errors.Is(err, ErrConflict) {
			status.Reason = "conflict"
		}
		return status, m
	}
	status.Restorable = fact(true)
	status.Reason = "ready"
	if !yes(status.Matches) {
		status.Reason = "already_restored"
	}
	return status, m
}

func readStateForInspection(id string, base *operation) (store.File, obj, error) {
	if base != nil {
		return readState(id, base.config.Target)
	}
	f, e := store.Read(records(id, ".json"), true)
	if e != nil {
		return f, nil, e
	}
	m, e := readRecord(f)
	return f, m, e
}

func Inspect(id string) Inspection {
	if id == "kimi" {
		return Inspection{Configured: Lookup(id).Executable() != "", Detail: "built-in toolbar; use /usage for quotas"}
	}
	o, err := readConfiguration(id)
	ids := []string{id}
	if id == "codex" {
		ids = append(ids, "codex-footer")
	}
	s := Inspection{Detail: "not managed", Records: make(map[string]RecordStatus)}
	var previous obj
	for _, key := range ids {
		status, m := inspectRecord(key, o)
		s.Records[key] = status
		if key == id {
			previous = m
		}
	}
	if err != nil {
		s.Detail = err.Error()
		s.Issue = "invalid_config"
		return s
	}
	if id == "codex" {
		n, footer := s.Records["codex"], s.Records["codex-footer"]
		// A pending journal or an invalid record blocks writes in both
		// directions. An edited footer also blocks native changes.
		for key, status := range s.Records {
			peer := n
			if key == "codex" {
				peer = footer
			}
			if yes(status.Restorable) && (peer.Pending == nil || yes(peer.Pending) || peer.Present == nil || yes(peer.Present) && (!yes(peer.Readable) || key == "codex" && !yes(peer.Matches))) {
				status.Reason = "blocked_by_peer"
				status.Restorable = fact(false)
				s.Records[key] = status
			}
		}
	}
	for _, key := range ids {
		status := s.Records[key]
		if yes(status.Restorable) {
			s.Recovery = append(s.Recovery, key)
		}
		switch status.Reason {
		case "absent", "ready", "already_restored":
		default:
			if s.Issue == "" || status.Reason != "blocked_by_peer" {
				s.Issue = "recovery_" + status.Reason
			}
		}
	}
	current := s.Records[id]
	s.Configured = yes(current.Matches)
	if s.Configured {
		s.Detail = "managed settings match"
	} else if previous != nil {
		s.Detail = "managed settings changed"
	}
	switch id {
	case "claude", "agy":
		if s.Configured && !commandAvailable(id, previous) {
			s.Configured = false
			s.Detail = "configured launcher unavailable"
		}
		if previous == nil && isHUDCommand(values.Text(values.Map(o.settings["statusLine"])["command"])) {
			s.Detail = missingRecord(id).Error()
		}
	case "kiro":
		if e := validateKiroSettings(o.settings); e != nil {
			s.Issue = "invalid_config"
			s.Detail = e.Error()
			s.Configured = false
		}
	case "codex":
		items, _, e := statusLine(o.settings)
		if e != nil {
			s.Issue = "invalid_config"
			s.Detail = e.Error()
			s.Configured = false
			break
		}
		s.Native = s.Configured
		if previous == nil && hasPrefix(items) {
			s.Detail = missingRecord(id).Error()
		}
		s.Selection = choiceName(o.settings)
		switch s.Selection {
		case "llm-hud-mcp":
			if !registered(o.settings) {
				s.Configured = false
				s.Detail = "missing or disabled MCP registration"
			} else if (!hasPrefix(items) && previous == nil) || s.Native {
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
	if s.Issue != "" {
		s.Configured = false
	}
	return s
}
