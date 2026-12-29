from importlib import import_module

from llm_hud.providers.base import Provider, ProviderCapabilities

# Keep capabilities importable without importing provider implementations.
# minimum_version applies to the base integration, not optional transports.
CAPABILITIES = {
    "claude": ProviderCapabilities(
        "ClaudeProvider",
        "claude",
        "command",
        ("model", "cwd", "context", "quota"),
        minimum_version=(1, 0, 71),
    ),
    "codex": ProviderCapabilities(
        "CodexProvider",
        "codex",
        "native",
        ("model", "cwd", "five-hour-quota", "weekly-quota", "context"),
        on_demand_metrics=("quota-details",),
        watch=True,
        mcp=True,
        minimum_version=(0, 99, 0),
    ),
    "agy": ProviderCapabilities(
        "AgyProvider",
        "agy",
        "command",
        ("model", "cwd", "context", "quota"),
    ),
    # The desktop IDE also installs a command named kiro.
    "kiro": ProviderCapabilities(
        "KiroProvider",
        "kiro-cli",
        "native",
        ("model", "cwd", "context", "quota", "credits"),
        minimum_version=(3, 1, 0),
    ),
    "kimi": ProviderCapabilities(
        "KimiProvider",
        "kimi",
        "builtin",
        ("model", "cwd", "context"),
        on_demand_metrics=("quota",),
    ),
}
PROVIDER_IDS = tuple(CAPABILITIES)
RENDER_PROVIDER_IDS = tuple(
    k for k, v in CAPABILITIES.items() if v.integration == "command"
)
WATCH_PROVIDER_IDS = tuple(k for k, v in CAPABILITIES.items() if v.watch)
MCP_PROVIDER_IDS = tuple(k for k, v in CAPABILITIES.items() if v.mcp)


def _load(provider_id: str) -> Provider:
    module = import_module(f"llm_hud.providers.{provider_id}")
    class_name = CAPABILITIES[provider_id].class_name
    return getattr(module, class_name)()


def providers() -> list[Provider]:
    return [_load(provider_id) for provider_id in PROVIDER_IDS]


def provider_by_id(provider_id: str) -> Provider:
    if provider_id not in CAPABILITIES:
        raise KeyError(provider_id)
    return _load(provider_id)
