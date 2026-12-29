package main

import (
	"bytes"
	"context"
	"os/exec"
	"time"
)

type boundedBuffer struct {
	buffer   bytes.Buffer
	limit    int
	overflow bool
}

func (b *boundedBuffer) Write(p []byte) (int, error) {
	n := min(len(p), b.limit-b.buffer.Len())
	if n < len(p) {
		b.overflow = true
	}
	_, _ = b.buffer.Write(p[:n])
	return len(p), nil
}
func (b *boundedBuffer) String() string { return b.buffer.String() }

func process(ctx context.Context, exe string, args ...string) *exec.Cmd {
	cmd := exec.CommandContext(ctx, exe, args...)
	isolate(cmd)
	cmd.WaitDelay = 300 * time.Millisecond
	return cmd
}
