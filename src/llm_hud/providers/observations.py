"""Best-effort, bounded cache of Claude quota observations, without identifiers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from llm_hud.paths import provider_observation_path
from llm_hud.providers.claude_payload import RATE_LIMIT_WINDOWS, Limits
from llm_hud.providers.payload import number
from llm_hud.storage import atomic_write_json

OBSERVATION_SCHEMA = 1
MAX_OBSERVATION_BYTES = 8 * 1024
_MAX_PREVIOUS = 5


def _read_observations(path: Path) -> dict[str, Any]:
    try:
        if path.is_symlink() or not path.is_file():
            return {}
        with path.open("rb") as handle:
            raw = handle.read(MAX_OBSERVATION_BYTES + 1)
        if len(raw) > MAX_OBSERVATION_BYTES:
            return {}
        payload = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return {}
    if not isinstance(payload, dict) or payload.get("schema") != OBSERVATION_SCHEMA:
        return {}
    windows = payload.get("windows")
    return windows if isinstance(windows, dict) else {}


def _recent(entry: object, now: float) -> list[dict[str, float | None]]:
    if not isinstance(entry, dict):
        return []
    previous = entry.get("previous")
    candidates = [entry]
    if isinstance(previous, list):
        candidates.extend(previous[:_MAX_PREVIOUS])
    valid = []
    for candidate in candidates:
        if not isinstance(candidate, dict):
            continue
        stamp = number(candidate.get("observed_at"))
        if stamp is None or not 0 <= now - stamp <= 7 * 86400:
            continue
        valid.append(
            {
                "used": number(candidate.get("used")),
                "resets_at": number(candidate.get("resets_at")),
                "observed_at": stamp,
            }
        )
    return valid


def record_observations(parsed: Limits, now: float) -> dict[str, float]:
    """Remember recent value/reset pairs so an older session can't refresh its age
    just by alternating with a newer one. Never infer an upstream fetch time.
    """
    if not parsed:
        return {}
    path = provider_observation_path("claude")
    recorded = _read_observations(path)
    ages: dict[str, float] = {}
    windows: dict[str, Any] = {}
    # A missing window carries no information about a different session.
    keys = dict.fromkeys([key for key, _ in RATE_LIMIT_WINDOWS] + list(parsed))
    for key in keys:
        history = _recent(recorded.get(key), now)
        if key in parsed:
            used, reset = parsed[key]
            match = next(
                (
                    row
                    for row in history
                    if row["used"] == used and row["resets_at"] == reset
                ),
                None,
            )
            if match is None:
                match = {"used": used, "resets_at": reset, "observed_at": now}
                history.insert(0, match)
            stamp = match["observed_at"]
            assert stamp is not None
            ages[key] = now - stamp
        if history:
            windows[key] = dict(history[0])
            if len(history) > 1:
                windows[key]["previous"] = history[1 : _MAX_PREVIOUS + 1]
    if windows != recorded:
        try:
            atomic_write_json(
                path,
                {"schema": OBSERVATION_SCHEMA, "windows": windows},
                follow_symlinks=False,
            )
        except OSError:
            pass  # The age marker is cosmetic.
    return ages
