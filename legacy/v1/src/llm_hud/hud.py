from __future__ import annotations

import math
import os
import re
import time
import unicodedata
from dataclasses import dataclass
from datetime import datetime
from pathlib import PurePosixPath, PureWindowsPath

from llm_hud.paths import home_dir
from llm_hud.preferences import ANSI_COLORS, DEFAULT, WINDOW_FIELDS, Palette, Style


ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")
CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f]")
BAR_WIDTH = 10
# Claude Code refreshes rate limits only when an API response arrives, so a
# window can sit unchanged for minutes.  Mark one stale once it has outlived
# several status-line ticks, which is long enough that the number on screen
# no longer describes the current session.
STALE_AFTER_SECONDS = 120.0
WINDOWS_DRIVE_RE = re.compile(r"^[A-Za-z]:[\\/]")


@dataclass(frozen=True)
class UsageWindow:
    label: str
    used: float | None = None
    resets_at: float | None = None
    age_seconds: float | None = None
    remaining: float | None = None
    # Counted quotas have no denominator. Never represent them as a percentage.
    remaining_amount: int | None = None


@dataclass(frozen=True)
class HudSnapshot:
    provider: str
    model: str | None = None
    effort: str | None = None
    cwd: str | None = None
    windows: tuple[UsageWindow, ...] = ()
    columns: int | None = None


def _style(text: str, code: str, enabled: bool) -> str:
    return f"\033[{code}m{text}\033[0m" if enabled else text


def _sanitize(value: str) -> str:
    """Strip control characters from upstream-supplied display fields."""
    return CONTROL_RE.sub("", value)


def _char_width(char: str) -> int:
    if unicodedata.combining(char):
        return 0
    return 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1


def _display_width(value: str) -> int:
    if "\x1b" in value:
        value = ANSI_RE.sub("", value)
    if value.isascii():
        return len(value)
    return sum(1 if char.isascii() else _char_width(char) for char in value)


def _truncate_left(value: str, width: int) -> str:
    """Keep the right end of value within width display columns."""
    if _display_width(value) <= width:
        return value
    kept: list[str] = []
    used = 1  # the ellipsis
    for char in reversed(value):
        char_width = _char_width(char)
        if used + char_width > width:
            break
        kept.append(char)
        used += char_width
    return "…" + "".join(reversed(kept))


def _compact_path(value: str | None) -> str | None:
    if not value:
        return None
    path_value = os.path.expanduser(value)
    # Keep an explicit override in the caller's path syntax. Converting it to
    # the host's concrete Path first would turn `/home/...` into `\home\...`
    # on Windows before the pure-path comparison below.
    home_override = os.environ.get("LLM_HUD_HOME")
    if home_override:
        home_value: str | None = os.path.expanduser(home_override)
    else:
        try:
            home_value = str(home_dir())
        except (OSError, RuntimeError, ValueError, KeyError):
            home_value = None

    # cwd is upstream data, so its syntax need not match the host running the HUD
    # (tests, remote sessions, and WSL can all cross that boundary). Pure paths let
    # us interpret Windows paths consistently on every platform. Prefer an
    # explicitly POSIX cwd over a Windows-shaped local home so `/tmp` remains
    # `/tmp` when the portable test suite runs on Windows.
    if WINDOWS_DRIVE_RE.match(path_value) or path_value.startswith(("\\\\", "//")):
        path_type = PureWindowsPath
    elif path_value.startswith("/"):
        path_type = PurePosixPath
    elif home_value and (
        WINDOWS_DRIVE_RE.match(home_value) or home_value.startswith(("\\\\", "//"))
    ):
        path_type = PureWindowsPath
    else:
        path_type = PurePosixPath

    path = path_type(path_value)
    if not home_value:
        return path.as_posix()
    home = path_type(home_value)
    try:
        relative = path.relative_to(home)
    except ValueError:
        return path.as_posix()
    return "~" if not relative.parts else f"~/{relative.as_posix()}"


def _percent_value(value: float | None) -> int | None:
    """Rounded percentage; color thresholds must follow the displayed number."""
    # NaN survives the min/max clamp and would crash int(); the render hot
    # path must degrade to missing data instead.
    if value is None or math.isnan(value):
        return None
    value = max(0.0, min(100.0, value))
    if value >= 99.5:
        return 100
    if value <= 0.5:
        return 0
    return int(f"{value:.0f}")


def _percent(value: float | None) -> str:
    if value is not None and math.isfinite(value) and value > 100:
        return f"{value:.0f}%"
    rounded = _percent_value(value)
    return "--" if rounded is None else f"{rounded}%"


def _used_color(value: float | None, colors: Palette) -> str:
    rounded = _percent_value(value)
    if rounded is None:
        return "status-metadata"
    if rounded <= 40:
        return colors.normal
    if rounded <= 70:
        return colors.warning
    return colors.critical


def _reset_text(window: UsageWindow) -> str | None:
    if window.resets_at is None:
        return None
    try:
        reset = datetime.fromtimestamp(window.resets_at).astimezone()
    except (OSError, OverflowError, ValueError):
        return None
    return reset.strftime("%H:%M" if window.label == "5h" else "%a %H:%M")


def _now() -> float:
    return time.time()


def _age_text(seconds: float) -> str:
    """A one-unit observation age; the marker only has to convey the order."""
    minutes = int(seconds // 60)
    if minutes < 60:
        return f"·{max(1, minutes)}m"
    hours = minutes // 60
    return f"·{hours}h" if hours < 24 else f"·{hours // 24}d"


def _window_segment(
    window: UsageWindow,
    color: bool,
    now: float,
    show_age: bool = True,
    show_reset: bool = True,
    label_width: int = 2,
    compact: bool = False,
    bar_width: int = BAR_WIDTH,
    dense: bool = False,
    style: Style = DEFAULT,
) -> str:
    gap = " " if dense else "  "
    used = window.used
    if used is not None and math.isnan(used):
        used = None
    remaining = window.remaining
    if remaining is not None and math.isnan(remaining):
        remaining = None
    # Past its reset time the window has rolled over, so the last observation
    # describes a window that no longer exists.  Report missing data rather
    # than a percentage that is certainly wrong.
    expired = window.resets_at is not None and now > window.resets_at
    if window.remaining_amount is not None:
        amount = "--" if expired else f"{window.remaining_amount} left"
        reset = "pending" if expired else _reset_text(window) if show_reset else None
        suffix = gap + _style(f"↻ {reset}", "2", color) if show_reset and reset else ""
        return f"{window.label}{gap}{amount}{suffix}"
    if expired:
        used = None
        remaining = None
    stale = (
        not expired
        and window.age_seconds is not None
        and window.age_seconds >= STALE_AFTER_SECONDS
    )
    shown = remaining if remaining is not None else used
    if shown is None:
        filled = 0
    else:
        bounded = max(0.0, min(100.0, shown))
        filled = int(bounded * bar_width / 100 + 0.5)
    # A stale window drops to the dim tone so the usage colors only ever speak
    # for a current observation.
    risk = 100.0 - remaining if remaining is not None else used
    tone = "2" if stale else ANSI_COLORS.get(_used_color(risk, style.colors), "2")
    if compact:
        direction = "left" if remaining is not None else "used"
        summary = "--" if shown is None else f"{_percent(shown)} {direction}"
        return _style(f"{window.label} {summary}", tone, color)
    bar = _style("█" * filled, tone, color) + _style(
        "░" * (bar_width - filled), "2", color
    )
    value = _percent(shown)
    percent = _style(value if dense else value.rjust(4), tone, color)
    # A stale window trades "used" for the age marker, so it occupies the same
    # width as the current one it replaces and going stale never reflows the
    # row.  Suppressing the marker then genuinely buys columns back.
    if shown is not None and (not stale or not style.show_age):
        qualifier = "left" if remaining is not None else "used"
        percent = f"{percent} {_style(qualifier, '2', color)}"
    parts = [window.label if dense else window.label.ljust(label_width)]
    if bar_width:
        parts.append(bar)
    parts.append(percent)
    if expired:
        if show_reset:
            parts.append(_style("↻ pending", "2", color))
        return gap.join(parts)
    reset = _reset_text(window) if show_reset else None
    if reset:
        parts.append(_style(f"↻ {reset}", "2", color))
    if stale and show_age:
        parts.append(_style(_age_text(window.age_seconds), "2", color))
    return gap.join(parts)


def window_text(
    window: UsageWindow, style: Style = DEFAULT
) -> tuple[str, str, str | None]:
    """Compact status, semantic color and separate reset label for a host UI."""
    now = _now()
    remaining = window.remaining
    risk = window.used if remaining is None else 100.0 - remaining
    reset = _reset_text(window)
    if window.resets_at is not None and now > window.resets_at:
        risk = None
        reset = "pending"
    color = _used_color(risk, style.colors)
    segment = _window_segment(
        window,
        False,
        now,
        show_reset=False,
        show_age=style.show_age,
        bar_width=0 if style.density == "text" else 5,
        dense=True,
        style=style,
    )
    return segment, color, reset if style.show_reset else None


def visible_windows(
    windows: tuple[UsageWindow, ...], style: Style
) -> tuple[UsageWindow, ...]:
    if style.windows is None:
        return windows
    return tuple(
        window
        for field in style.windows
        for window in windows
        if (window.label if window.label in WINDOW_FIELDS else "other") == field
    )


def render_header(
    snapshot: HudSnapshot, columns: int, color: bool, style: Style
) -> str:
    accent = "1;" + ANSI_COLORS.get(style.colors.accent, "38;5;208")
    parts = []
    for field in style.header:
        value = getattr(snapshot, field)
        if not value:
            continue
        value = _sanitize(value)
        if field == "model" and style.show_effort and snapshot.effort:
            effort = _sanitize(snapshot.effort)
            if effort:
                value = f"{value} {effort}"
        if field == "cwd":
            value = _compact_path(value)
        if not value:
            continue
        available = columns - (3 if parts else 0)
        if available < (2 if parts else 1):
            break
        value = _truncate_left(value, available)
        columns = available - _display_width(value)
        if field != "model":
            value = _style(value, accent if field == "provider" else "2", color)
        parts.append(value)
    return " · ".join(parts)


def render_hud(
    snapshot: HudSnapshot, color: bool = True, *, style: Style = DEFAULT
) -> str:
    columns = snapshot.columns if snapshot.columns and snapshot.columns > 0 else 120
    color = color and style.color
    header = render_header(snapshot, columns, color, style)
    windows = visible_windows(snapshot.windows, style)
    if not windows:
        return header or "-" * min(2, columns)

    now = _now()
    width = max([2, *(_display_width(w.label) for w in windows)])
    dense_layout = style.density != "auto"
    default_cells = {"auto": BAR_WIDTH, "compact": 5, "text": 0}[style.density]

    def segment(
        window: UsageWindow,
        *,
        dense: bool = dense_layout,
        bar_width: int = default_cells,
        **options: bool,
    ) -> str:
        return _window_segment(
            window,
            color,
            now,
            label_width=width,
            dense=dense,
            bar_width=bar_width,
            style=style,
            **options,
        )

    def row(
        *, dense: bool = dense_layout, bar_width: int = default_cells, **options: bool
    ) -> str:
        return ("  " if dense else "    ").join(
            segment(window, dense=dense, bar_width=bar_width, **options)
            for window in windows
        )

    prefix = header + "\n" if header else ""
    # Shed the least load-bearing field first, and only give every window its
    # own line once nothing else can go.  The reset time is supplementary,
    # while the age marker reports that the number beside it may already be
    # wrong, so the marker outlives the timestamp by one step.
    ladder = []
    if style.show_reset:
        ladder.append({"show_reset": True, "show_age": style.show_age})
    if style.show_age and any(w.age_seconds is not None for w in windows):
        ladder.append({"show_reset": False, "show_age": True})
    ladder.append({"show_reset": False, "show_age": False})
    bars = sum(w.remaining_amount is None for w in windows)
    for options in ladder:
        line = row(**options)
        if _display_width(line) <= columns:
            return prefix + line
        # Context plus quota windows often miss fitting by a few columns.
        # Tighten spacing first, then resize every bar by the same amount.
        if not dense_layout and len(windows) >= 3:
            tight = row(dense=True, **options)
            excess = _display_width(tight) - columns
            if excess <= 0:
                return prefix + tight
            if bars and options.get("show_reset") is False:
                cells = BAR_WIDTH - math.ceil(excess / bars)
                if cells >= 5:
                    return prefix + row(dense=True, bar_width=cells, **options)

    # One window per line buys back every field, but a single segment can
    # still outgrow a very narrow terminal, and a line Claude Code wraps
    # itself defeats the point of laying them out here.  Shed again per line.
    lines = []
    for window in windows:
        for options in ladder:
            line = segment(window, **options)
            if _display_width(line) <= columns:
                break
        else:
            line = segment(
                window,
                show_reset=False,
                show_age=style.show_age,
                dense=True,
                bar_width=0 if style.density == "text" else 5,
            )
            if _display_width(line) > columns:
                line = segment(window, show_reset=False, compact=True)
            if _display_width(line) > columns:
                # Avoid showing a truncated number as a different quantity.
                line = _truncate_left(window.label + " --", columns)
        lines.append(line)
    return prefix + "\n".join(lines)
