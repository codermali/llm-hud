"""Shared decoding for status-line inputs. No configuration or account access."""

from __future__ import annotations

import json
import math
import os
from typing import Any

from llm_hud.hud import UsageWindow


def decode_payload(raw: bytes) -> dict[str, Any]:
    try:
        value = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        return {}
    return value if isinstance(value, dict) else {}


def number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    try:
        parsed = float(value)
    except OverflowError:
        return None
    return parsed if math.isfinite(parsed) else None


def percentage(window: object, key: str) -> float | None:
    value = number(window.get(key)) if isinstance(window, dict) else None
    return None if value is None else max(0.0, min(100.0, value))


def context_windows(context: object) -> tuple[UsageWindow, ...]:
    used = percentage(context, "used_percentage")
    remaining = percentage(context, "remaining_percentage")
    if remaining is None:
        if used is None:
            return ()
        remaining = 100.0 - used
    if used is None:
        used = 100.0 - remaining
    return (UsageWindow("ctx", used, remaining=remaining),)


def workspace_dir(payload: dict[str, Any]) -> str | None:
    workspace = payload.get("workspace")
    cwd = workspace.get("current_dir") if isinstance(workspace, dict) else None
    if not isinstance(cwd, str):
        cwd = payload.get("cwd")
    return cwd if isinstance(cwd, str) else None


def terminal_columns(payload: dict[str, Any]) -> int | None:
    try:
        columns = int(os.environ.get("COLUMNS", ""))
    except ValueError:
        pass
    else:
        if columns > 0:
            return columns
    terminal = payload.get("terminal")
    columns = terminal.get("columns") if isinstance(terminal, dict) else None
    return columns if type(columns) is int and columns > 0 else None
