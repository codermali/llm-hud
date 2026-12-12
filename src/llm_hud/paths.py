from __future__ import annotations

import os
from pathlib import Path


def home_dir() -> Path:
    override = os.environ.get("LLM_HUD_HOME")
    return Path(override).expanduser() if override else Path.home()


def state_dir() -> Path:
    override = os.environ.get("LLM_HUD_STATE_DIR")
    if override:
        return Path(override).expanduser()
    return home_dir() / ".config" / "llm-hud"


def provider_state_path(provider_id: str) -> Path:
    return state_dir() / "providers" / f"{provider_id}.json"


def provider_journal_path(provider_id: str) -> Path:
    """A pending install/uninstall transaction journal for one provider."""
    return state_dir() / "providers" / f"{provider_id}.journal.json"


def provider_observation_path(provider_id: str) -> Path:
    """Where a provider records what it last saw, for staleness reporting."""
    return state_dir() / "observations" / f"{provider_id}.json"


def claude_settings_path() -> Path:
    override = os.environ.get("LLM_HUD_CLAUDE_SETTINGS")
    if override:
        return Path(override).expanduser()
    # Claude Code documents CLAUDE_CONFIG_DIR as its configuration root.
    config_dir = os.environ.get("CLAUDE_CONFIG_DIR")
    if config_dir:
        return Path(config_dir).expanduser() / "settings.json"
    return home_dir() / ".claude" / "settings.json"


def codex_config_path() -> Path:
    override = os.environ.get("LLM_HUD_CODEX_CONFIG")
    if override:
        return Path(override).expanduser()
    codex_home = os.environ.get("CODEX_HOME")
    if codex_home:
        return Path(codex_home).expanduser() / "config.toml"
    return home_dir() / ".codex" / "config.toml"


def agy_settings_path() -> Path:
    override = os.environ.get("LLM_HUD_AGY_SETTINGS")
    if override:
        return Path(override).expanduser()
    return home_dir() / ".gemini" / "antigravity-cli" / "settings.json"


def _valid_kiro_home(raw: str, default_home: Path) -> Path | None:
    """Honor KIRO_HOME under Kiro CLI's documented path boundary.

    Kiro CLI ignores a relative path, a filesystem root, the user's home
    directory, or one of its ancestors and falls back to ~/.kiro.
    """
    candidate = Path(raw)
    if not candidate.is_absolute():
        return None
    try:
        resolved = candidate.resolve(strict=False)
        resolved_home = default_home.resolve(strict=False)
    except (OSError, ValueError, RuntimeError):
        return None
    if (
        resolved.parent == resolved
        or resolved == resolved_home
        or resolved in resolved_home.parents
    ):
        return None
    return candidate


def kiro_config_path() -> Path:
    override = os.environ.get("LLM_HUD_KIRO_CONFIG")
    if override:
        return Path(override).expanduser()
    home = home_dir()
    kiro_home = os.environ.get("KIRO_HOME")
    if kiro_home:
        valid = _valid_kiro_home(kiro_home, home)
        if valid is not None:
            return valid / "settings" / "cli.json"
    return home / ".kiro" / "settings" / "cli.json"
