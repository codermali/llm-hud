// Command llm-hud runs without Python, a model API key or a background service.
package main

import (
	"context"
	_ "embed"
	"errors"
	"fmt"
	"io"
	"math"
	"os"
	"os/signal"
	"slices"
	"strings"
	"time"

	"github.com/spf13/pflag"

	"github.com/codermali/llm-hud/v2/internal/integration"
	"github.com/codermali/llm-hud/v2/internal/values"
)

type obj = values.Object

//go:embed VERSION
var rawVersion string

var version = strings.TrimSpace(rawVersion)

const usage = `llm-hud — coding CLI status lines

Usage: llm-hud <command> [options]

  self-install                      Copy this binary to the user bin directory
  providers                         List clients and available integrations
  preview [claude|agy|codex|codex-watch|all] [--columns N] [--config FILE]
  render claude|agy                 Render a JSON status-line payload on stdin
  install [--provider NAME] [--dry-run]
  uninstall [--provider NAME] [--forget]
  doctor [--provider NAME] [--live] [--quota] [--json]
  codex-footer status|enable|native|restore
  mcp codex                         Serve Codex footer requests on stdio
  watch codex [--once] [--interval SECONDS]

Use --no-color with preview, render or watch. Run <command> --help for options.
Providers: claude, codex, agy, kiro, kimi, all`

type options struct {
	command, target, provider, config             string
	dry, forget, noColor, json, live, quota, once bool
	width                                         int
	interval                                      float64
}

var help = errors.New("help")

func parse(args []string) (options, error) {
	var o options
	if len(args) == 0 {
		return o, errors.New("missing command")
	}
	o.command = args[0]
	fs := pflag.NewFlagSet(o.command, pflag.ContinueOnError)
	fs.SetOutput(io.Discard)
	usageFlag := fs.BoolP("help", "h", false, "show help")
	switch o.command {
	case "install", "uninstall", "doctor", "preview":
		fs.StringVar(&o.provider, "provider", "", "target one client or all")
	}
	switch o.command {
	case "install":
		fs.BoolVar(&o.dry, "dry-run", false, "show changes without writing settings or recovery data")
	case "uninstall":
		fs.BoolVar(&o.forget, "forget", false, "abandon recovery records only (explicit --provider required)")
	case "doctor":
		fs.BoolVar(&o.json, "json", false, "machine-readable diagnostics, excluding paths and client output")
		fs.BoolVar(&o.live, "live", false, "check clients and replay local samples")
		fs.BoolVar(&o.quota, "quota", false, "query account quota through Codex or Antigravity (implies --live)")
	case "preview":
		fs.IntVar(&o.width, "columns", 0, "simulate a terminal width")
		fs.IntVar(&o.width, "width", 0, "alias for --columns")
		fs.StringVar(&o.config, "config", "", "use this JSON display configuration")
	case "watch":
		fs.BoolVar(&o.once, "once", false, "show one reading and exit")
		fs.Float64Var(&o.interval, "interval", 30, "refresh interval in seconds")
	case "render", "mcp", "codex-footer", "providers", "self-install":
	default:
		return o, errors.New("unknown command")
	}
	if slices.Contains([]string{"render", "preview", "watch"}, o.command) {
		fs.BoolVar(&o.noColor, "no-color", false, "disable ANSI styling")
	}
	if err := fs.Parse(args[1:]); err != nil {
		return o, err
	}
	if *usageFlag {
		fmt.Println(usage)
		fmt.Print("\nOptions for ", o.command, ":\n", fs.FlagUsages())
		return o, help
	}
	if fs.NArg() > 1 {
		return o, errors.New("too many arguments")
	}
	o.target = fs.Arg(0)
	switch o.command {
	case "render":
		if o.target != "claude" && o.target != "agy" {
			return o, errors.New("render requires claude or agy")
		}
	case "watch", "mcp":
		if o.target != "codex" {
			return o, errors.New("expected codex")
		}
		if o.command == "watch" && (o.interval < 1e-9 || o.interval > 9e9 || math.IsNaN(o.interval)) {
			return o, errors.New("invalid --interval")
		}
	case "codex-footer":
		if !slices.Contains([]string{"status", "enable", "native", "restore"}, o.target) {
			return o, errors.New("invalid footer action")
		}
	case "preview":
		if o.provider != "" && fs.NArg() > 0 {
			return o, errors.New("provide one preview target")
		}
		if o.target == "" {
			o.target = o.provider
		}
		if o.target == "" {
			o.target = "all"
		}
		if !slices.Contains([]string{"all", "claude", "agy", "codex", "codex-watch"}, o.target) {
			return o, errors.New("unknown preview target")
		}
		if (fs.Changed("width") || fs.Changed("columns")) && o.width <= 0 {
			return o, errors.New("--columns must be positive")
		}
	default:
		if fs.NArg() != 0 {
			return o, errors.New("unexpected argument")
		}
		if o.forget && o.provider == "" {
			return o, errors.New("--forget requires --provider <name>; no backups removed")
		}
		if o.provider == "" && fs.Changed("provider") {
			return o, errors.New("empty --provider")
		}
		if o.provider == "" {
			o.provider = "all"
		}
		if o.provider != "all" && integration.Lookup(o.provider).ID == "" {
			return o, errors.New("unknown provider")
		}
	}
	return o, nil
}
func configure(o options) int {
	if o.dry {
		fmt.Println("Dry run. Client settings and recovery records will stay unchanged.")
	}
	action := o.command
	if o.forget {
		action = "forget"
	}
	count, code := 0, 0
	for _, c := range integration.Clients {
		if o.provider != "all" && o.provider != c.ID {
			continue
		}
		if action == "install" && o.provider == "all" && c.Executable() == "" {
			continue
		}
		count++
		result, err := integration.Apply(c.ID, action, o.dry)
		if err != nil {
			kind := "error"
			if errors.Is(err, integration.ErrConflict) {
				kind = "conflict"
			}
			fmt.Printf("[%s] %s: %v\n", kind, c.ID, err)
			code = 1
			continue
		}
		fmt.Printf("[%s] %s: %s\n", result.Status, c.ID, result.Message)
	}
	if count == 0 {
		fmt.Println("No supported coding-agent CLI was detected.")
		return 1
	}
	return code
}

func run(args []string) int {
	if len(args) == 1 {
		switch args[0] {
		case "--version", "version":
			fmt.Println("llm-hud", version)
			return 0
		case "--help", "-h", "help":
			fmt.Println(usage)
			return 0
		}
	}
	o, err := parse(args)
	if err == help {
		return 0
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, err)
		fmt.Fprintln(os.Stderr, usage)
		return 2
	}
	switch o.command {
	case "self-install":
		err = deploy()
	case "providers":
		for _, p := range integration.Clients {
			found := "not detected"
			if p.Executable() != "" {
				found = "detected"
			}
			fmt.Println(strings.Join([]string{p.ID, found, p.Mode, p.Metrics, p.OnDemand}, "\t"))
		}
	case "install", "uninstall":
		return configure(o)
	case "preview":
		err = preview(o)
	case "render":
		err = render(o)
	case "doctor":
		return doctor(o)
	case "codex-footer":
		if o.target == "status" {
			var text string
			text, err = integration.FooterStatus()
			if err == nil {
				fmt.Println(text)
			}
		} else {
			if o.target != "restore" {
				err = probeFooter()
			}
			if err == nil {
				var result integration.Result
				result, err = integration.Apply("codex-footer", o.target, false)
				if err == nil {
					fmt.Printf("[%s] codex-footer: %s\n", result.Status, result.Message)
				}
			}
		}
	case "mcp":
		err = serve(os.Stdin, os.Stdout)
	case "watch":
		ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt)
		defer cancel()
		err = watch(ctx, o, time.Duration(o.interval*float64(time.Second)))
		if ctx.Err() != nil {
			return 130
		}
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "llm-hud:", err)
		return 1
	}
	return 0
}
func main() { os.Exit(run(os.Args[1:])) }
