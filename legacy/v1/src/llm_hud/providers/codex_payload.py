"""Normalize the different Codex App Server and status-line snapshot schemas."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from llm_hud.hud import HudSnapshot, UsageWindow
from llm_hud.providers.payload import context_windows, number

STATUSLINE_TOOL = "llm_hud_statusline"


@dataclass(frozen=True)
class RateLimitGroup:
    identifier: str
    name: str | None
    windows: tuple[UsageWindow, ...]


def _duration_label(minutes: float) -> str:
    rounded = int(minutes)
    if minutes == rounded:
        if rounded % (24 * 60) == 0:
            return f"{rounded // (24 * 60)}d"
        if rounded % 60 == 0:
            return f"{rounded // 60}h"
        return f"{rounded}m"
    return f"{minutes:g}m"


def _window(
    value: object, role: str, *, mcp: bool = False
) -> tuple[float, UsageWindow] | None:
    if not isinstance(value, dict):
        return None
    used = number(value.get("used_percent" if mcp else "usedPercent"))
    raw_duration = value.get("window_minutes" if mcp else "windowDurationMins")
    duration = number(raw_duration)
    if used is None:
        return None
    if raw_duration is not None and (duration is None or duration <= 0):
        return None
    resets_at = number(value.get("resets_at" if mcp else "resetsAt"))
    return duration or math.inf, UsageWindow(
        _duration_label(duration) if duration is not None else role,
        max(0.0, used if mcp else min(100.0, used)),
        resets_at=resets_at,
    )


def _group(value: object, fallback_id: str) -> RateLimitGroup | None:
    if not isinstance(value, dict):
        return None
    identifier = value.get("limitId")
    if not isinstance(identifier, str) or not identifier:
        identifier = fallback_id
    name = value.get("limitName")
    if not isinstance(name, str) or not name.strip():
        name = None
    parsed = [
        window
        for key in ("primary", "secondary")
        if (window := _window(value.get(key), key)) is not None
    ]
    parsed.sort(key=lambda item: item[0])
    if not parsed:
        return None
    return RateLimitGroup(identifier, name, tuple(item[1] for item in parsed))


def rate_limit_groups(payload: object) -> tuple[RateLimitGroup, ...]:
    if not isinstance(payload, dict):
        return ()
    candidates: dict[str, object] = {}
    by_id = payload.get("rateLimitsByLimitId")
    if isinstance(by_id, dict):
        candidates.update(by_id)
    backward_compatible = payload.get("rateLimits")
    if isinstance(backward_compatible, dict):
        identifier = backward_compatible.get("limitId")
        key = identifier if isinstance(identifier, str) and identifier else "codex"
        candidates.setdefault(key, backward_compatible)

    groups = tuple(
        group
        for identifier, value in candidates.items()
        if (group := _group(value, identifier)) is not None
    )

    def sort_key(group: RateLimitGroup) -> tuple[bool, str]:
        has_five_hour = any(window.label == "5h" for window in group.windows)
        return not has_five_hour, (group.name or group.identifier).casefold()

    return tuple(sorted(groups, key=sort_key))


def _object(value: object) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def statusline_snapshot(state: object) -> HudSnapshot:
    """Use only the displayed thread and its Codex quota, never a different bucket."""
    state = _object(state)
    thread = _object(state.get("thread"))
    model = _object(thread.get("model"))
    windows = context_windows(_object(thread.get("usage")).get("context"))
    groups = _object(state.get("account")).get("rate_limits")
    if isinstance(groups, list):
        matches = [g for g in groups if _object(g).get("limit_id") == "codex"]
        if len(matches) == 1:
            parsed = [
                window
                for key in ("primary", "secondary")
                if (window := _window(matches[0].get(key + "_limit"), key, mcp=True))
                is not None
            ]
            windows += tuple(w for _, w in sorted(parsed, key=lambda pair: pair[0]))
    return HudSnapshot(
        provider="Codex",
        model=_text(model.get("display_name")) or _text(model.get("id")),
        effort=_text(model.get("reasoning_level")),
        cwd=_text(_object(thread.get("workspace")).get("cwd")),
        windows=windows,
    )
