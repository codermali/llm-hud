"""Antigravity CLI status-line JSON to HUD, including model-specific quotas."""

from __future__ import annotations

import re
import time
from datetime import datetime, timedelta, timezone
from typing import Any

from llm_hud.hud import HudSnapshot, UsageWindow, render_hud
from llm_hud.providers.payload import (
    context_windows,
    number,
    terminal_columns,
    workspace_dir,
)

_EFFORT_SUFFIX_ALIASES: dict[str, tuple[str, ...]] = {
    "xhigh": ("xhigh", "extra", "extra high"),
}
_PAREN_SUFFIX_RE = re.compile(r"^(.*\S)\s+\(([^()]+)\)$")
_ISO_TIMESTAMP_RE = re.compile(
    r"^(\d{4})-(\d{2})-(\d{2})[T ](\d{2}):(\d{2}):(\d{2})"
    r"(?:\.(\d{1,9}))?"
    r"(Z|[+-]\d{2}:\d{2})$"
)

_THIRD_PARTY_MODEL_TOKENS = frozenset(
    (
        "claude",
        "gpt",
        "3p",
        "anthropic",
        "openai",
        "opus",
        "sonnet",
        "haiku",
        "o1",
        "o3",
        "o4",
    )
)
_GEMINI_MODEL_TOKENS = frozenset(
    ("gemini", "orchestrator", "carbon", "neon", "hydrogen", "argon")
)
_BUCKET_WINDOW_SUFFIXES: tuple[tuple[str, str], ...] = (
    ("-5h", "5h"),
    ("_5h", "5h"),
    ("-five-hour", "5h"),
    ("_five_hour", "5h"),
    ("-weekly", "7d"),
    ("_weekly", "7d"),
    ("-7d", "7d"),
    ("_7d", "7d"),
    ("-seven-day", "7d"),
    ("_seven_day", "7d"),
)


def _parse_iso_timestamp(value: object) -> float | None:
    """Parse an RFC 3339 / ISO-8601 timestamp across Python 3.9+."""
    if not isinstance(value, str):
        return None
    match = _ISO_TIMESTAMP_RE.match(value.strip())
    if not match:
        return None
    year, month, day, hour, minute, second, fraction, tz_part = match.groups()
    microsecond = int(fraction[:6].ljust(6, "0")) if fraction else 0
    if tz_part == "Z":
        tz = timezone.utc
    else:
        sign = 1 if tz_part[0] == "+" else -1
        tz_hours = int(tz_part[1:3])
        tz_minutes = int(tz_part[4:6])
        if tz_hours > 23 or tz_minutes > 59:
            return None
        tz = timezone(sign * timedelta(hours=tz_hours, minutes=tz_minutes))
    try:
        parsed = datetime(
            int(year),
            int(month),
            int(day),
            int(hour),
            int(minute),
            int(second),
            microsecond,
            tzinfo=tz,
        )
    except ValueError:
        return None
    return parsed.timestamp()


def _model_and_effort(payload: dict[str, Any]) -> tuple[str | None, str | None]:
    model = payload.get("model")
    model_name: str | None = None
    effort: str | None = None
    if isinstance(model, dict):
        display_name = model.get("display_name")
        raw_id = model.get("id")
        if isinstance(display_name, str) and display_name.strip():
            model_name = display_name.strip()
        elif isinstance(raw_id, str) and raw_id.strip():
            model_name = raw_id.strip()
        raw_effort = model.get("effort")
        if isinstance(raw_effort, str) and raw_effort.strip():
            effort = raw_effort.strip()
    if effort is None:
        top_effort = payload.get("effort")
        level = top_effort.get("level") if isinstance(top_effort, dict) else None
        if isinstance(level, str) and level.strip():
            effort = level.strip()
    # Antigravity display names often embed the effort in parentheses, such as
    # "Gemini 4 Carbon (High)" alongside effort="high". Strip the redundant
    # suffix so the HUD renders "Gemini 4 Carbon high" without duplication,
    # while preserving non-effort qualifiers like "Orchestrator (Carbon)".
    if model_name and effort:
        match = _PAREN_SUFFIX_RE.match(model_name)
        if match:
            suffix = match.group(2).strip().lower()
            aliases = _EFFORT_SUFFIX_ALIASES.get(effort.lower(), (effort.lower(),))
            if suffix in aliases:
                model_name = match.group(1)
    return model_name, effort


def _context_window(payload: dict[str, Any]) -> tuple[UsageWindow, ...]:
    context = payload.get("context_window")
    if not isinstance(context, dict):
        return ()
    size = number(context.get("context_window_size"))
    if size is not None and size <= 0:
        return ()
    windows = context_windows(context)
    if windows and windows[0].used == windows[0].remaining == 0:
        return ()
    return windows


def _model_tokens(model: object) -> set[str]:
    if not isinstance(model, dict):
        return set()
    parts = [
        value.lower()
        for key in ("id", "display_name")
        if isinstance((value := model.get(key)), str) and value
    ]
    if not parts:
        return set()
    return {token for token in re.split(r"[^a-z0-9]+", " ".join(parts)) if token}


def _quota_family_for_model(tokens: set[str]) -> str | None:
    if not tokens:
        return None
    if tokens & _THIRD_PARTY_MODEL_TOKENS:
        return "3p"
    if tokens & _GEMINI_MODEL_TOKENS:
        return "gemini"
    return None


def _classify_bucket_key(bucket_id: str) -> tuple[str, str] | None:
    lowered = bucket_id.strip().lower()
    for suffix, label in _BUCKET_WINDOW_SUFFIXES:
        if lowered.endswith(suffix) and len(lowered) > len(suffix):
            return lowered[: -len(suffix)], label
    if lowered in ("5h", "five_hour", "five-hour"):
        return "", "5h"
    if lowered in ("weekly", "7d", "seven_day", "seven-day"):
        return "", "7d"
    return None


def _quota_window(label: str, entry: object, now: float) -> UsageWindow | None:
    if not isinstance(entry, dict) or entry.get("disabled") is True:
        return None
    resets_at = _parse_iso_timestamp(entry.get("reset_time"))
    if resets_at is None:
        reset_in = number(entry.get("reset_in_seconds"))
        if reset_in is not None and reset_in >= 0:
            resets_at = now + reset_in
    fraction = number(entry.get("remaining_fraction"))
    if fraction is not None:
        used = (1.0 - max(0.0, min(1.0, fraction))) * 100.0
        return UsageWindow(label, used, resets_at=resets_at)
    amount = number(entry.get("remaining_amount"))
    if amount is not None and amount >= 0 and amount.is_integer():
        return UsageWindow(label, resets_at=resets_at, remaining_amount=int(amount))
    return None


def _quota_windows(
    payload: dict[str, Any], *, now: float | None = None
) -> tuple[UsageWindow, ...]:
    """Resolve ownership per period before interpreting any balance.

    An unusable specific bucket masks the corresponding parent bucket. An
    entirely absent period can still be supplied by the parent or shared pool.
    """
    quota = payload.get("quota")
    if not isinstance(quota, dict) or not quota:
        return ()
    tokens = _model_tokens(payload.get("model"))
    if tokens & _GEMINI_MODEL_TOKENS and tokens & _THIRD_PARTY_MODEL_TOKENS:
        return ()
    parent = _quota_family_for_model(tokens)
    if parent:
        tokens.add(parent)
    candidates: dict[str, list[tuple[int, object]]] = {"5h": [], "7d": []}
    for key, entry in quota.items():
        classified = _classify_bucket_key(key) if isinstance(key, str) else None
        if classified is None:
            continue
        family, label = classified
        if not family:
            rank = 0
        elif family == parent:
            rank = 1
        else:
            qualifiers = set(re.findall("[a-z0-9]+", family))
            if not qualifiers or not qualifiers <= tokens:
                continue
            rank = 1 + len(qualifiers)
        candidates[label].append((rank, entry))

    current_time = time.time() if now is None else now
    windows = []
    for label, options in candidates.items():
        if not options:
            continue
        highest = max(rank for rank, _ in options)
        matches = [value for rank, value in options if rank == highest]
        if len(matches) != 1:
            continue
        window = _quota_window(label, matches[0], current_time)
        if window is not None:
            windows.append(window)
    return tuple(windows)


def snapshot_from_payload(
    payload: dict[str, Any], *, now: float | None = None
) -> HudSnapshot:
    model_name, effort = _model_and_effort(payload)
    width = payload.get("terminal_width")
    return HudSnapshot(
        provider="Antigravity",
        model=model_name,
        effort=effort,
        cwd=workspace_dir(payload),
        windows=_context_window(payload) + _quota_windows(payload, now=now),
        columns=width
        if type(width) is int and width > 0
        else terminal_columns(payload),
    )


def render_footer(payload: dict[str, Any], color: bool = True) -> str:
    return render_hud(snapshot_from_payload(payload), color=color)
