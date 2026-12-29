"""Small, declarative display preferences shared by terminal and MCP renderers."""

from __future__ import annotations

import json
import os
import stat
from pathlib import Path
from typing import NamedTuple

from llm_hud.paths import state_dir
from llm_hud.providers import MCP_PROVIDER_IDS, RENDER_PROVIDER_IDS
from llm_hud.storage import loads_json_strict


MAX_CONFIG_BYTES = 64 * 1024
PROVIDERS = (*RENDER_PROVIDER_IDS, *MCP_PROVIDER_IDS)
ANSI_COLORS = {
    "black": "30",
    "red": "31",
    "green": "32",
    "yellow": "33",
    "blue": "34",
    "magenta": "35",
    "cyan": "36",
    "white": "37",
}
WINDOW_FIELDS = ("ctx", "5h", "7d", "spend", "other")


class Palette(NamedTuple):
    accent: str | None = None
    normal: str = "green"
    warning: str = "yellow"
    critical: str = "red"


class Style(NamedTuple):
    header: tuple[str, ...] = ("provider", "model", "cwd")
    windows: tuple[str, ...] | None = None
    show_effort: bool = True
    show_reset: bool = True
    show_age: bool = True
    density: str = "auto"
    color: bool = True
    colors: Palette = Palette()


DEFAULT = Style()


class PreferenceError(ValueError):
    pass


def config_path() -> Path:
    override = os.environ.get("LLM_HUD_CONFIG")
    return Path(override).expanduser() if override else state_dir() / "config.json"


def _merge(base: Style, data: object, context: str) -> Style:
    if not isinstance(data, dict):
        raise PreferenceError(f"{context} must be a JSON object")
    values = {}
    for key, value in data.items():
        field = f"{context}.{key}"
        if key in ("header", "windows"):
            names = DEFAULT.header if key == "header" else WINDOW_FIELDS
            if (
                not isinstance(value, list)
                or not all(v in names for v in value)
                or len(set(value)) != len(value)
            ):
                raise PreferenceError(
                    f"{field} must list unique fields from {', '.join(names)}"
                )
            values[key] = tuple(value)
        elif key in ("show_effort", "show_reset", "show_age", "color"):
            if not isinstance(value, bool):
                raise PreferenceError(f"{field} must be true or false")
            values[key] = value
        elif key == "density":
            if value not in ("auto", "compact", "text"):
                raise PreferenceError(f"{field} must be auto, compact or text")
            values[key] = value
        elif key == "colors":
            if not isinstance(value, dict) or not all(
                k in Palette._fields and isinstance(v, str) and v in ANSI_COLORS
                for k, v in value.items()
            ):
                raise PreferenceError(
                    f"{field} requires accent, normal, warning or critical with named ANSI colors"
                )
            values[key] = base.colors._replace(**value)
        else:
            raise PreferenceError(f"unknown setting in {context}: {key!r}")
    style = base._replace(**values)
    if not style.header and style.windows == ():
        raise PreferenceError(f"{context} must keep at least one field")
    return style


def read_styles(path: Path | None = None) -> dict[str, Style]:
    """Parse the full file once, rejecting typos even in inactive overrides."""
    explicit = path is not None or bool(os.environ.get("LLM_HUD_CONFIG"))
    try:
        path = path.expanduser() if path is not None else config_path()
        if not stat.S_ISREG(path.stat().st_mode):
            raise PreferenceError("expected a regular JSON file")
        with path.open("rb") as handle:
            raw = handle.read(MAX_CONFIG_BYTES + 1)
        if len(raw) > MAX_CONFIG_BYTES:
            raise PreferenceError("configuration exceeds 64 KiB")
        data = loads_json_strict(raw.decode("utf-8"))
    except FileNotFoundError:
        if explicit:
            raise PreferenceError("configuration file not found") from None
        return dict.fromkeys(PROVIDERS, DEFAULT)
    except PreferenceError:
        raise
    except json.JSONDecodeError as error:
        raise PreferenceError(
            f"invalid JSON at line {error.lineno}, column {error.colno}"
        ) from None
    except (OSError, RuntimeError, ValueError) as error:
        raise PreferenceError(
            "cannot read valid UTF-8 JSON with unique keys"
        ) from error
    if not isinstance(data, dict):
        raise PreferenceError("configuration must be a JSON object")
    schema = data.pop("schema", 1)
    if type(schema) is not int or schema != 1:
        raise PreferenceError("unsupported display schema (expected 1)")
    overrides = data.pop("providers", {})
    if not isinstance(overrides, dict) or not set(overrides).issubset(PROVIDERS):
        raise PreferenceError("providers must contain only claude, agy or codex")
    common = _merge(DEFAULT, data, "config")
    return {
        key: _merge(common, overrides[key], f"providers.{key}")
        if key in overrides
        else common
        for key in PROVIDERS
    }


def active_style(provider: str) -> Style:
    """A bad preference must not break the client's status line."""
    try:
        return read_styles()[provider]
    except PreferenceError:
        return DEFAULT
