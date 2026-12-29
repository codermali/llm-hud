package main

import (
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

// Implement the provider's public CLI and stdio contracts in the test
// executable. An unexpected client operation fails instead of falling through
// to a PATH lookup or a real account.
func clientFixture(args []string) (int, bool) {
	mode := os.Getenv("LLM_HUD_TEST_SCENARIO")
	key := strings.Join(args, " ")
	if key == "app-server" {
		return fixtureServer(mode), true
	}
	if mode == "" {
		return 0, false
	}
	switch key {
	case "--version":
		fmt.Println("client 3.14.0 private-fixture")
	case "app-server --help":
		fmt.Println("--strict-config --print-startup-config")
	case "app-server --strict-config --print-startup-config":
		if mode == "refuse-footer" {
			return 1, true
		}
		if mode == "probe-footer" {
			cwd, _ := os.Getwd()
			dir := os.Getenv("CODEX_HOME")
			wd, _ := os.Stat(cwd)
			info, err := os.Stat(dir)
			data, e := os.ReadFile(filepath.Join(dir, "config.toml"))
			if err != nil || e != nil || !os.SameFile(wd, info) || !strings.Contains(string(data), "llm_hud_statusline") || strings.Contains(string(data), "private-fixture") {
				return 3, true
			}
		}
		fmt.Println(`{"value":"private-fixture"}`)
	case "usage --json":
		switch mode {
		case "quota-failure":
			fmt.Fprintln(os.Stderr, "private-fixture")
			return 9, true
		case "malformed":
			fmt.Println("not a JSON result")
		default:
			fmt.Println(`{"command":{"data":{"groups":[{"buckets":[{"id":"gemini-5h","remaining_fraction":0.73},{"id":"gemini-weekly","remaining_amount":42},{"id":"other-5h","disabled":true,"remaining_amount":10}]},{"buckets":[{"id":"3p-weekly","remaining_fraction":0.32},{"id":"unknown","remaining_amount":1}]}]}}}`)
		}
	case "settings chat.statusLine.tui --format json", "settings chat.statusLine.lite --format json":
		if mode == "disabled-lite" && strings.Contains(key, "lite") {
			fmt.Println(`{"usage":true,"credits":false,"sessionCredits":true}`)
		} else {
			fmt.Println(`{"usage":true,"credits":true,"sessionCredits":true}`)
		}
	case "--help":
		fmt.Println("commands: doctor")
	case "doctor --help":
		fmt.Println("tui")
	case "doctor tui":
		if mode == "bad-toolbar" {
			return 1, true
		}
	default:
		return 0, false
	}
	return 0, true
}

func fixtureServer(mode string) int {
	dec, enc := json.NewDecoder(os.Stdin), json.NewEncoder(os.Stdout)
	initialized := false
	for {
		var msg obj
		if dec.Decode(&msg) != nil {
			return 0
		}
		id := msg["id"]
		switch msg["method"] {
		case "initialized":
			initialized = true
			continue
		case "initialize":
			if mode == "closed" {
				return 0
			}
			if mode == "login-error" {
				_ = enc.Encode(obj{"id": id, "error": obj{"message": "private-fixture"}})
				continue
			}
			_ = enc.Encode(obj{"id": id, "result": obj{}})
		case "account/rateLimits/read":
			if !initialized {
				return 3
			}
			result := obj{"rateLimits": obj{"primary": obj{"usedPercent": 45, "windowDurationMins": 300}}}
			switch mode {
			case "pending":
				if id == float64(3) {
					if e := os.WriteFile(os.Getenv("LLM_HUD_TEST_WAITING"), nil, 0600); e != nil {
						return 4
					}
					continue
				}
			case "no-quota":
				result = obj{}
			case "quota-failure":
				_ = enc.Encode(obj{"id": id, "error": obj{"message": "private-fixture"}})
				continue
			case "noise":
				fmt.Println("unrelated output")
				_ = enc.Encode(obj{"id": -1, "result": obj{}})
				_ = enc.Encode(obj{"method": "event", "id": id})
			case "weekly-only":
				result = obj{"rateLimitsByLimitId": obj{"codex": obj{"secondary": obj{"usedPercent": 12, "windowDurationMins": 10080}}}}
			case "multi":
				result = obj{"rateLimitsByLimitId": obj{
					"codex": obj{"primary": obj{"usedPercent": 19, "windowDurationMins": 300}, "secondary": obj{"usedPercent": 33, "windowDurationMins": 10080}},
					"extra": obj{"primary": obj{"usedPercent": 91}},
				}}
			}
			if enc.Encode(obj{"id": id, "result": result}) != nil {
				return 1
			}
		default:
			return 2
		}
	}
}
