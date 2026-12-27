#!/usr/bin/env python3
"""Measure per-tick Claude and Antigravity render latency of an installed launcher.

Usage:
    python3 scripts/bench_render.py /path/to/bin/llm-hud --provider all --runs 30

Produce an isolated install first, e.g.:
    LLM_HUD_INSTALL_DIR=/tmp/hud/root LLM_HUD_BIN_DIR=/tmp/hud/bin \
    LLM_HUD_STATE_DIR=/tmp/hud/state \
    LLM_HUD_CLAUDE_SETTINGS=/tmp/hud/claude.json \
    LLM_HUD_CODEX_CONFIG=/tmp/hud/codex.toml \
    LLM_HUD_AGY_SETTINGS=/tmp/hud/agy.json \
    LLM_HUD_KIRO_CONFIG=/tmp/hud/kiro.json \
    LLM_HUD_CLAUDE_BIN=python3 LLM_HUD_CODEX_BIN= LLM_HUD_AGY_BIN= \
    LLM_HUD_KIRO_BIN= LLM_HUD_KIMI_BIN= ./install.sh

This script measures the complete launcher-to-render path. It does not split
interpreter startup, stable-control validation, imports, or rendering. Compare
runs only when the pinned interpreter, filesystem, hardware, and cache state
are recorded and comparable.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import statistics
import subprocess
import tempfile
import time


def measure(launcher: str, provider: str, runs: int) -> float:
    payload = json.dumps(
        {
            "model": {
                "display_name": "Gemini 4 Carbon" if provider == "agy" else "Opus"
            },
            "cwd": "/workspace/project",
            "context_window": {"remaining_percentage": 82},
            "rate_limits": {
                "five_hour": {"used_percentage": 24},
                "seven_day": {"used_percentage": 41},
            },
            "quota": {
                "gemini-5h": {"remaining_fraction": 0.76},
                "gemini-weekly": {"remaining_fraction": 0.59},
            },
        }
    ).encode("utf-8")
    times: list[float] = []
    # Never invoke the user's delegated status line or modify their cache.
    with tempfile.TemporaryDirectory() as state:
        env = {**os.environ, "LLM_HUD_STATE_DIR": state, "COLUMNS": "120"}
        env.pop("LLM_HUD_CONFIG", None)
        for _ in range(runs + 2):
            start = time.perf_counter()
            result = subprocess.run(
                [launcher, "render", provider, "--no-color"],
                input=payload,
                env=env,
                stdout=subprocess.PIPE,
                check=True,
                timeout=10,
            )
            times.append((time.perf_counter() - start) * 1000.0)
            if not all(
                token in result.stdout for token in (b"82% left", b"24%", b"41%")
            ):
                raise RuntimeError(f"{provider} did not render all three windows")
    warm = sorted(times[2:])
    p95 = warm[math.ceil(0.95 * runs) - 1]
    print(
        f"render {provider} per tick over {runs} runs: "
        f"median {statistics.median(warm):.1f} ms, p95 {p95:.1f} ms, "
        f"min {warm[0]:.1f} ms, max {warm[-1]:.1f} ms"
    )
    return p95


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("launcher")
    parser.add_argument(
        "--provider", choices=("claude", "agy", "all"), default="claude"
    )
    parser.add_argument("--runs", type=int, default=15)
    parser.add_argument(
        "--max-p95-ms", type=float, help="fail if a measured p95 exceeds this budget"
    )
    args = parser.parse_args()
    if args.runs <= 0:
        parser.error("--runs must be positive")
    budget = args.max_p95_ms
    if budget is not None and (not math.isfinite(budget) or budget <= 0):
        parser.error("--max-p95-ms must be finite and positive")
    providers = ("claude", "agy") if args.provider == "all" else (args.provider,)
    latencies = [measure(args.launcher, provider, args.runs) for provider in providers]
    return int(budget is not None and max(latencies) > budget)


if __name__ == "__main__":
    raise SystemExit(main())
