package main

import (
	"bufio"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"strings"
	"time"

	"golang.org/x/term"

	"github.com/codermali/llm-hud/v2/internal/hud"
	"github.com/codermali/llm-hud/v2/internal/integration"
	"github.com/codermali/llm-hud/v2/internal/values"
)

type appServer struct {
	ctx     context.Context
	cancel  context.CancelFunc
	command *exec.Cmd
	input   io.WriteCloser
	output  *bufio.Scanner
	next    int
}

func startServer(ctx context.Context, command string) (*appServer, error) {
	if command == "" {
		return nil, errors.New("codex CLI was not detected")
	}
	child, cancel := context.WithCancel(ctx)
	cmd := process(child, command, "app-server")
	in, e := cmd.StdinPipe()
	if e != nil {
		cancel()
		return nil, e
	}
	out, e := cmd.StdoutPipe()
	if e != nil {
		cancel()
		in.Close()
		return nil, e
	}
	if e = cmd.Start(); e != nil {
		cancel()
		return nil, errors.New("could not start Codex App Server")
	}
	s := &appServer{child, cancel, cmd, in, bufio.NewScanner(out), 0}
	s.output.Buffer(make([]byte, 8192), maxLine)
	if _, e = s.request("initialize", obj{"clientInfo": obj{"name": "llm_hud", "title": "LLM HUD", "version": version}}); e == nil {
		e = json.NewEncoder(in).Encode(obj{"method": "initialized", "params": obj{}})
	}
	if e != nil {
		s.close()
		return nil, e
	}
	return s, nil
}
func (s *appServer) request(method string, params obj) (obj, error) {
	id := s.next
	s.next++
	timer := time.AfterFunc(15*time.Second, s.cancel)
	defer timer.Stop()
	if err := json.NewEncoder(s.input).Encode(obj{"method": method, "params": params, "id": id}); err != nil {
		return nil, errors.New("cannot send Codex request")
	}
	for s.output.Scan() {
		msg, e := values.Decode(s.output.Bytes())
		if e != nil {
			continue
		}
		n, ok := values.Int(msg["id"])
		if !ok || n != id || msg["method"] != nil {
			continue
		}
		result := values.Map(msg["result"])
		if msg["error"] != nil || result == nil {
			return nil, errors.New("Codex rejected the request or returned invalid data")
		}
		return result, nil
	}
	if s.ctx.Err() != nil {
		return nil, errors.New("Codex request cancelled or timed out")
	}
	return nil, errors.New("Codex stopped responding or sent an oversized message")
}
func (s *appServer) read() ([]hud.Snapshot, error) {
	p, err := s.request("account/rateLimits/read", obj{})
	if err != nil {
		return nil, err
	}
	groups := hud.Groups(p)
	if len(groups) == 0 {
		return nil, errors.New("Codex returned no readable quota windows")
	}
	return groups, nil
}
func (s *appServer) close() {
	s.input.Close()
	timer := time.AfterFunc(time.Second, s.cancel)
	defer timer.Stop()
	_ = s.command.Wait()
	s.cancel()
}
func watch(ctx context.Context, o options, interval time.Duration) error {
	s, err := startServer(ctx, integration.Lookup("codex").Executable())
	if err != nil {
		return err
	}
	defer s.close()
	tty := term.IsTerminal(int(os.Stdout.Fd()))
	cwd, _ := os.Getwd()
	rows := 0
	defer func() {
		if tty && rows > 0 {
			fmt.Println()
		}
	}()
	for {
		groups, err := s.read()
		if err != nil {
			return err
		}
		st, _ := styles("")
		rendered := renderer(st, "codex", tty && !o.noColor).Panel(groups, cwd, columns())
		if tty {
			if rows > 0 {
				fmt.Print("\r")
				if rows > 1 {
					fmt.Printf("\x1b[%dA", rows-1)
				}
				fmt.Print("\x1b[J")
			}
			fmt.Print(rendered)
		} else {
			if rows > 0 {
				fmt.Println()
			}
			fmt.Println(rendered)
		}
		rows = 1 + strings.Count(rendered, "\n")
		if o.once {
			return nil
		}
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(interval):
		}
	}
}
