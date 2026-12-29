"""Claude Code status-line JSON to HUD. Quota windows are independently optional."""

from __future__ import annotations

from typing import Any, Optional

from llm_hud.hud import HudSnapshot, UsageWindow, render_hud
from llm_hud.providers.payload import (
    context_windows,
    number,
    terminal_columns,
    workspace_dir,
)

# Claude Code reserves space on both sides, in addition to user padding.
STATUS_LINE_GUTTER = 4
RATE_LIMIT_WINDOWS = (
    ("five_hour", "5h"),
    ("seven_day", "7d"),
    ("spend_limit", "spend"),
)
Limits = dict[str, tuple[Optional[float], Optional[float]]]


def parsed_limits(payload: dict[str, Any]) -> Limits:
    limits = payload.get("rate_limits")
    parsed: Limits = {}
    if not isinstance(limits, dict):
        return parsed
    for key, _ in RATE_LIMIT_WINDOWS:
        window = limits.get(key)
        if not isinstance(window, dict):
            continue
        used = number(window.get("used_percentage"))
        if used is not None:
            # Gateway users can exceed the spend cap. Only the bar saturates.
            used = max(0.0, used)
            if key != "spend_limit":
                used = min(100.0, used)
        parsed[key] = used, number(window.get("resets_at"))
    return parsed


def snapshot_from_payload(
    payload: dict[str, Any],
    *,
    ages: dict[str, float] | None = None,
    limits: Limits | None = None,
    padding: int = 0,
) -> HudSnapshot:
    model = payload.get("model")
    model_name = model.get("display_name") if isinstance(model, dict) else None
    effort = payload.get("effort")
    level = effort.get("level") if isinstance(effort, dict) else None
    if limits is None:
        limits = parsed_limits(payload)
    ages = ages or {}
    windows = context_windows(payload.get("context_window")) + tuple(
        UsageWindow(label, *limits[key], age_seconds=ages.get(key))
        for key, label in RATE_LIMIT_WINDOWS
        if key in limits
    )
    columns = terminal_columns(payload)
    if columns is not None:
        columns = max(1, columns - STATUS_LINE_GUTTER - 2 * padding)
    return HudSnapshot(
        provider="Claude",
        model=model_name if isinstance(model_name, str) else None,
        effort=level if isinstance(level, str) and level else None,
        cwd=workspace_dir(payload),
        windows=windows,
        columns=columns,
    )


def render_footer(
    payload: dict[str, Any], color: bool = True, *, ages: dict[str, float] | None = None
) -> str:
    return render_hud(snapshot_from_payload(payload, ages=ages), color=color)
