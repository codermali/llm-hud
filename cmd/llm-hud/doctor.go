package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/codermali/llm-hud/v2/internal/hud"
	"github.com/codermali/llm-hud/v2/internal/integration"
	"github.com/codermali/llm-hud/v2/internal/values"
)

// Capture only bounded stdout. Public results below are assembled from a
// whitelist, never from errors, process arguments or raw client responses.
func probe(exe, dir string, env []string, data []byte, args ...string) ([]byte, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	cmd := process(ctx, exe, args...)
	cmd.Dir = dir
	if env != nil {
		cmd.Env = append(os.Environ(), env...)
	}
	cmd.Stdin = bytes.NewReader(data)
	out := &boundedBuffer{limit: 8 << 20}
	isVersion := len(args) == 1 && args[0] == "--version"
	diagnostic := &boundedBuffer{limit: 64 << 10}
	if isVersion {
		cmd.Stderr = diagnostic
	}
	cmd.Stdout = out
	if e := cmd.Run(); e != nil || out.overflow {
		return nil, errors.New("client check failed")
	}
	if isVersion && len(bytes.TrimSpace(out.buffer.Bytes())) == 0 {
		if diagnostic.overflow {
			return nil, errors.New("version output too large")
		}
		if v := versionOf(diagnostic.buffer.Bytes()); v != "" {
			return []byte(v), nil
		}
	}
	return out.buffer.Bytes(), nil
}
func probeFooter() error {
	exe := integration.Lookup("codex").Executable()
	if exe == "" {
		return errors.New("codex CLI was not detected")
	}
	dir, e := os.MkdirTemp("", "llm-hud-probe-*")
	if e != nil {
		return e
	}
	defer os.RemoveAll(dir)
	if e = integration.ProbeConfig(dir); e != nil {
		return e
	}
	if _, e = probe(exe, dir, []string{"CODEX_HOME=" + dir}, nil, "app-server", "--strict-config", "--print-startup-config"); e != nil {
		return errors.New("Codex did not accept status_line_provider; check /statusline")
	}
	return nil
}

var semver = regexp.MustCompile(`\b[vV]?([0-9]{1,4}\.[0-9]{1,4}\.[0-9]{1,4})\b`)

func versionOf(banner []byte) string {
	if groups := semver.FindStringSubmatch(strings.SplitN(strings.TrimSpace(string(banner)), "\n", 2)[0]); groups != nil {
		return groups[1]
	}
	return ""
}
func older(v, minimum string) bool {
	if v == "" || minimum == "" {
		return false
	}
	a, b := strings.Split(v, "."), strings.Split(minimum, ".")
	for i, x := range a {
		n, _ := strconv.Atoi(x)
		m, _ := strconv.Atoi(b[i])
		if n != m {
			return n < m
		}
	}
	return false
}

func replay(id string) bool {
	tmp, e := os.MkdirTemp("", "llm-hud-sample-*")
	if e != nil {
		return false
	}
	defer os.RemoveAll(tmp)
	self, e := os.Executable()
	if e != nil {
		return false
	}
	env := []string{"LLM_HUD_DELEGATING=1", "LLM_HUD_STATE_DIR=" + tmp, "LLM_HUD_CONFIG=", "COLUMNS=88", "NO_COLOR=1"}
	if id == "codex" {
		sample := []byte(`{"jsonrpc":"2.0","id":0,"method":"initialize"}
{"jsonrpc":"2.0","id":1,"method":"tools/list"}
{"jsonrpc":"2.0","id":2,"method":"resources/read","params":{"uri":"ui://llm-hud/codex","_meta":{"com.openai/codex-statusline-state":{"thread":{"usage":{"context":{"remaining_percentage":82}}}}}}}
`)
		out, e := probe(self, "", env, sample, "mcp", "codex")
		return e == nil && bytes.Contains(out, []byte(integration.StatusTool)) && bytes.Contains(out, []byte("82% left")) && !bytes.Contains(out, []byte(`"error"`))
	}
	sample := []byte(`{"model":{"display_name":"Gemini"},"context_window":{"remaining_percentage":82},"rate_limits":{"five_hour":{"used_percentage":24},"seven_day":{"used_percentage":41}},"quota":{"gemini-5h":{"remaining_fraction":0.76},"gemini-weekly":{"remaining_fraction":0.59}}}`)
	out, e := probe(self, "", env, sample, "render", id)
	if e != nil {
		return false
	}
	for _, t := range []string{"82% left", "24% used", "41% used"} {
		if !bytes.Contains(out, []byte(t)) {
			return false
		}
	}
	width := 88
	if id == "claude" {
		width = 84
	}
	for _, s := range strings.Split(string(out), "\n") {
		if hud.Width(s) > width {
			return false
		}
	}
	return true
}
func quotaCount(id, exe string) int {
	count := 0
	if id == "codex" {
		server, err := startServer(context.Background(), exe)
		if err != nil {
			return 0
		}
		defer server.close()
		groups, _ := server.read()
		for _, g := range groups {
			count += len(g.Windows)
		}
	} else {
		b, e := probe(exe, "", nil, nil, "usage", "--json")
		if e != nil {
			return 0
		}
		payload, _ := values.Decode(b)
		data := values.Map(values.Map(payload["command"])["data"])
		for _, group := range values.List(data["groups"]) {
			for _, v := range values.List(values.Map(group)["buckets"]) {
				if hud.ValidAgyBucket(values.Map(v), time.Now()) {
					count++
				}
			}
		}
	}
	return count
}

type check struct{ ID, Status, Description string }

func liveChecks(id, exe string, quota bool) []check {
	checks := []check{}
	add := func(name, description string, pass bool) {
		status := "ok"
		if !pass {
			status = "fail"
		}
		checks = append(checks, check{name, status, description})
	}
	run := func(args ...string) ([]byte, error) { return probe(exe, "", nil, nil, args...) }
	// Missing capability and a failed probe are different outcomes. Only
	// a successful, non-empty help response may justify a skip.
	supports := func(label string, args, required []string) bool {
		data, err := run(args...)
		help := strings.ToLower(strings.TrimSpace(string(data)))
		if err != nil || help == "" {
			add(label, "could not read client help", false)
			return false
		}
		for _, token := range required {
			if !strings.Contains(help, token) {
				checks = append(checks, check{label, "skip", "optional client check unavailable"})
				return false
			}
		}
		return true
	}
	switch id {
	case "claude", "agy":
		add("render", "88-column local sample replay", replay(id))
	case "codex":
		if supports("config", []string{"app-server", "--help"}, []string{"--strict-config", "--print-startup-config"}) {
			raw, err := run("app-server", "--strict-config", "--print-startup-config")
			_, e := values.Decode(raw)
			add("config", "Codex startup config in this directory", err == nil && e == nil)
		}
		add("mcp", "MCP sample replay, not the active session", replay(id))
	case "kiro":
		ok := true
		for _, s := range []string{"tui", "lite"} {
			raw, e := run("settings", "chat.statusLine."+s, "--format", "json")
			flags, decodeErr := values.Decode(raw)
			ok = ok && e == nil && decodeErr == nil
			for _, k := range []string{"usage", "credits", "sessionCredits"} {
				ok = ok && flags[k] == true
			}
		}
		add("settings", "Kiro usage switches for tui and lite", ok)
	case "kimi":
		if supports("toolbar", []string{"--help"}, []string{"doctor"}) && supports("toolbar", []string{"doctor", "--help"}, []string{"tui"}) {
			_, e := probe(exe, "", nil, nil, "doctor", "tui")
			add("toolbar", "Kimi toolbar validation", e == nil)
		}
	}
	if quota {
		count := quotaCount(id, exe)
		add("quota", fmt.Sprintf("%d readable quota window(s)", count), count > 0)
	}
	return checks
}
func maybe(s string) any {
	if s == "" {
		return nil
	}
	return s
}
func doctor(o options) int {
	live := o.live || o.quota
	status := 0
	problems := []string{}
	reports := []obj{}
	problem := func(code string) {
		problems = append(problems, code)
		status = 1
		if !o.json {
			fmt.Fprintln(os.Stderr, code)
		}
	}
	if o.quota && !slices.Contains([]string{"all", "codex", "agy"}, o.provider) {
		problem("unsupported_quota")
		status = 2
	} else {
		if _, err := styles(""); err != nil {
			problem("invalid_display_config")
			if !o.json {
				fmt.Fprintln(os.Stderr, err)
			}
		}
		ran, didQuota := false, false
		for _, p := range integration.Clients {
			if o.provider != "all" && o.provider != p.ID {
				continue
			}
			inspection := integration.Inspect(p.ID)
			exe := p.Executable()
			issues := []string{}
			if inspection.Issue != "" {
				issues = append(issues, inspection.Issue)
			}
			v := ""
			if exe == "" {
				if o.provider != "all" || inspection.Configured || integration.HasRecords(p.ID) || p.ID == "codex" && integration.HasRecords("codex-footer") {
					issues = append(issues, "missing_cli")
				}
			} else {
				banner, err := probe(exe, "", nil, nil, "--version")
				if err != nil || len(bytes.TrimSpace(banner)) == 0 {
					issues = append(issues, "version_probe_failed")
				} else {
					v = versionOf(banner)
					if older(v, p.Minimum) {
						issues = append(issues, "version_too_old")
					}
				}
				if !inspection.Configured {
					issues = append(issues, "not_configured")
				}
			}
			checks := []obj{}
			if !o.json {
				state := "not configured"
				if inspection.Configured {
					state = "configured"
				}
				if p.Mode == "builtin" {
					state = "built in"
				}
				if exe == "" {
					state = "not installed"
				}
				fmt.Printf("%s: %s %s; %s\n", p.ID, v, state, inspection.Detail)
				for _, name := range []string{p.ID, "codex-footer"} {
					if r, ok := inspection.Records[name]; ok && r.Reason != "absent" {
						fmt.Printf("  recovery %s: %s\n", name, r.Reason)
					}
				}
				for _, issue := range issues {
					fmt.Println("  [fail]", issue)
				}
			}
			if live && len(issues) == 0 && exe != "" {
				query := o.quota && (p.ID == "agy" || p.ID == "codex")
				didQuota = didQuota || query
				for _, c := range liveChecks(p.ID, exe, query) {
					ran = true
					checks = append(checks, obj{"id": c.ID, "status": c.Status})
					if c.Status == "fail" && !slices.Contains(issues, "check_failed") {
						issues = append(issues, "check_failed")
					}
					if !o.json {
						fmt.Printf("  [%s] %s\n", c.Status, c.Description)
					}
				}
			}
			if len(issues) > 0 {
				status = 1
			}
			report := obj{"id": p.ID, "integration": p.Mode, "available": exe != "", "configured": inspection.Configured, "version": maybe(v), "minimum_version": maybe(p.Minimum), "healthy": len(issues) == 0, "issues": issues, "checks": checks}
			if inspection.Records != nil {
				report["recovery_status"] = inspection.Records
			}
			if p.ID == "codex" {
				report["user_selection"] = maybe(inspection.Selection)
				report["native_configured"] = inspection.Native
				report["recovery"] = append([]string{}, inspection.Recovery...)
				report["session_verified"] = false
			}
			reports = append(reports, report)
		}
		if live && !ran {
			problem("no_live_target")
		} else if o.quota && !didQuota {
			problem("no_quota_target")
		}
	}
	if o.json {
		_ = json.NewEncoder(os.Stdout).Encode(obj{"schema": 1, "llm_hud_version": version, "healthy": status == 0, "live": live, "quota": o.quota, "issues": problems, "providers": reports})
	}
	return status
}
