"""Render local examples without opening clients, reading backups or observing usage."""

from __future__ import annotations

import time
from dataclasses import replace

from llm_hud.codex_mcp import footer_rows
from llm_hud.codex_watch import render_rate_limits
from llm_hud.hud import _display_width, _style, render_hud
from llm_hud.preferences import ANSI_COLORS, Style
from llm_hud.providers import agy_payload, claude_payload


def _codex_footer(state: object, columns: int, color: bool, style: Style) -> str:
    # Codex controls final wrapping and theme colors. Approximate them in a terminal.
    tones = {**ANSI_COLORS, "status-model": "1;38;5;208", "status-metadata": "2"}
    lines = []
    for row in footer_rows(state, style, min(64, columns)):
        line = ""
        for label, tone in row:
            if _display_width(label) > columns:
                label = "-" * min(columns, 2)
            if line and _display_width(line) + 2 + _display_width(label) > columns:
                lines.append(line)
                line = ""
            value = _style(label, tones[tone], color and style.color)
            line += ("  " if line else "") + value
        lines.append(line)
    return "\n".join(lines)


def preview(provider: str, styles: dict[str, Style], columns: int, color: bool) -> str:
    now = int(time.time())
    soon, later = now + 7200, now + 3 * 86400
    cwd = "projects/llm-hud"
    common = {
        "cwd": cwd,
        "effort": {"level": "high"},
        "context_window": {"remaining_percentage": 82},
    }
    examples = []
    if provider in ("all", "claude"):
        snapshot = claude_payload.snapshot_from_payload(
            {
                **common,
                "model": {"display_name": "Opus"},
                "rate_limits": {
                    "five_hour": {"used_percentage": 24, "resets_at": soon},
                    "seven_day": {"used_percentage": 76, "resets_at": later},
                    "spend_limit": {"used_percentage": 54},
                },
            }
        )
        snapshot = replace(
            snapshot, columns=max(1, columns - claude_payload.STATUS_LINE_GUTTER)
        )
        examples.append(render_hud(snapshot, color, style=styles["claude"]))
    if provider in ("all", "agy"):
        snapshot = agy_payload.snapshot_from_payload(
            {
                **common,
                "model": {"display_name": "Gemini"},
                "terminal_width": columns,
                "quota": {
                    "gemini-5h": {"remaining_fraction": 0.58, "reset_in_seconds": 7200},
                    "gemini-weekly": {
                        "remaining_amount": 47,
                        "reset_in_seconds": 3 * 86400,
                    },
                },
            },
            now=now,
        )
        examples.append(render_hud(snapshot, color, style=styles["agy"]))
    if provider in ("all", "codex"):
        state = {
            "thread": {
                "model": {"display_name": "GPT", "reasoning_level": "high"},
                "workspace": {"cwd": cwd},
                "usage": {"context": common["context_window"]},
            },
            "account": {
                "rate_limits": [
                    {
                        "limit_id": "codex",
                        "primary_limit": {
                            "used_percent": 24,
                            "window_minutes": 300,
                            "resets_at": soon,
                        },
                        "secondary_limit": {
                            "used_percent": 76,
                            "window_minutes": 10080,
                            "resets_at": later,
                        },
                    }
                ]
            },
        }
        examples.append(_codex_footer(state, columns, color, styles["codex"]))
    if provider in ("all", "codex-watch"):
        payload = {
            "rateLimits": {
                "primary": {
                    "usedPercent": 24,
                    "windowDurationMins": 300,
                    "resetsAt": soon,
                },
                "secondary": {
                    "usedPercent": 76,
                    "windowDurationMins": 10080,
                    "resetsAt": later,
                },
            }
        }
        examples.append(
            render_rate_limits(
                payload,
                cwd=cwd,
                columns=columns,
                color=color,
                style=styles["codex"],
            )
        )
    return "\n\n".join(examples)
