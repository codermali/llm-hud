"""Pins the provider-state upgrade compatibility contract.

A release must keep reading every state schema the previous release wrote
(N-1). Bumping a written schema is a conscious act: keep the old schema
readable, update the pins here, and describe the migration in the commit.
"""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from llm_hud.providers import agy, claude, codex, kiro
from llm_hud.providers.agy import AgyProvider, render as render_agy
from llm_hud.providers.claude import ClaudeProvider, render
from llm_hud.providers.codex import CodexProvider
from llm_hud.providers.kiro import KiroProvider
from llm_hud.storage import JOURNAL_SCHEMAS
from tests.support import Environment


# Schemas written by the previous release (v0.5.0), plus the schemas written by
# the current tree. Advance these pins after every release: the current runtime
# must continue to read N-1 state during an upgrade.
PREVIOUS_RELEASE_WRITES = {"claude": 2, "codex": 1}
CURRENT_WRITES = {"claude": 2, "codex": 1, "agy": 1, "kiro": 1}


class StateAbiTests(unittest.TestCase):
    def test_previous_release_schemas_stay_readable(self):
        for provider_id, module in (("claude", claude), ("codex", codex)):
            self.assertIn(
                PREVIOUS_RELEASE_WRITES[provider_id],
                module.STATE_SCHEMAS,
                provider_id,
            )
        for provider_id, module in (("agy", agy), ("kiro", kiro)):
            self.assertIn(
                CURRENT_WRITES[provider_id],
                module.STATE_SCHEMAS,
                provider_id,
            )
        self.assertEqual(JOURNAL_SCHEMAS, frozenset((1,)))

    def test_written_schemas_are_pinned(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config.toml"
            config.write_text("[tui]\n")
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(root / "settings.json"),
                LLM_HUD_CODEX_CONFIG=str(config),
                LLM_HUD_AGY_SETTINGS=str(root / "agy-settings.json"),
                LLM_HUD_KIRO_CONFIG=str(root / "kiro-cli.json"),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                ClaudeProvider().install("/opt/llm-hud")
                CodexProvider().install("ignored")
                AgyProvider().install("/opt/llm-hud")
                KiroProvider().install("ignored")
            providers_dir = root / "state" / "providers"
            for provider_id, schema in CURRENT_WRITES.items():
                written = json.loads(
                    (providers_dir / f"{provider_id}.json").read_text()
                )
                self.assertEqual(written["schema"], schema, provider_id)

    def test_future_schema_state_keeps_render_alive_and_blocks_writes(self):
        original_config = '[tui]\nstatus_line = ["current-dir"]\n'
        original_kiro = '{"chat.defaultModel": "claude-sonnet-4.6"}\n'
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            agy_settings = root / "agy-settings.json"
            config = root / "config.toml"
            kiro_config = root / "kiro-cli.json"
            config.write_text(original_config)
            kiro_config.write_text(original_kiro)
            providers_dir = root / "state" / "providers"
            providers_dir.mkdir(parents=True)
            future = json.dumps({"schema": 99})
            for name in ("claude", "codex", "agy", "kiro"):
                (providers_dir / f"{name}.json").write_text(future)
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_CODEX_CONFIG=str(config),
                LLM_HUD_AGY_SETTINGS=str(agy_settings),
                LLM_HUD_KIRO_CONFIG=str(kiro_config),
                LLM_HUD_STATE_DIR=str(root / "state"),
                COLUMNS=None,
            ):
                # The hot path must stay alive on state it cannot read.
                output = render(b'{"model":{"display_name":"Opus"}}', color=False)
                self.assertEqual(output, "Claude · Opus")
                agy_output = render_agy(
                    b'{"model":{"display_name":"Gemini 4 Carbon"}}', color=False
                )
                self.assertEqual(agy_output, "Antigravity · Gemini 4 Carbon")

                claude_result = ClaudeProvider().uninstall()
                codex_result = CodexProvider().uninstall()
                agy_result = AgyProvider().uninstall()
                kiro_result = KiroProvider().uninstall()
                configured, detail = ClaudeProvider().configured()
                agy_configured, agy_detail = AgyProvider().configured()
                kiro_configured, kiro_detail = KiroProvider().configured()

            for result in (claude_result, codex_result, agy_result, kiro_result):
                self.assertEqual(result.status, "error")
                self.assertIn("newer than supported", result.message)
            for is_cfg, cfg_detail in (
                (configured, detail),
                (agy_configured, agy_detail),
                (kiro_configured, kiro_detail),
            ):
                self.assertFalse(is_cfg)
                self.assertIn("newer than supported", cfg_detail)
            self.assertFalse(settings.exists())
            self.assertFalse(agy_settings.exists())
            self.assertEqual(config.read_text(), original_config)
            self.assertEqual(kiro_config.read_text(), original_kiro)
            for name in ("claude", "codex", "agy", "kiro"):
                self.assertEqual((providers_dir / f"{name}.json").read_text(), future)

    def test_stale_journal_never_deletes_or_overwrites_future_schema_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            agy_settings = root / "agy-settings.json"
            config = root / "config.toml"
            kiro_config = root / "kiro-cli.json"
            config.write_text("[tui]\n")
            kiro_config.write_text("{}\n")
            providers_dir = root / "state" / "providers"
            providers_dir.mkdir(parents=True)
            future = json.dumps({"schema": 99, "keep": "future-data"})
            stale_journal = json.dumps(
                {
                    "schema": 1,
                    "op": "uninstall",
                    "previous_state": {"schema": 1},
                    "pending_state": None,
                }
            )
            for name in ("claude", "codex", "agy", "kiro"):
                (providers_dir / f"{name}.json").write_text(future)
                (providers_dir / f"{name}.journal.json").write_text(stale_journal)

            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_CODEX_CONFIG=str(config),
                LLM_HUD_AGY_SETTINGS=str(agy_settings),
                LLM_HUD_KIRO_CONFIG=str(kiro_config),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                results = (
                    ClaudeProvider().uninstall(),
                    ClaudeProvider().install("/opt/llm-hud"),
                    CodexProvider().uninstall(),
                    CodexProvider().install("ignored"),
                    AgyProvider().uninstall(),
                    AgyProvider().install("/opt/llm-hud"),
                    KiroProvider().uninstall(),
                    KiroProvider().install("ignored"),
                )
            for result in results:
                self.assertEqual(result.status, "error", result.message)
                self.assertIn("newer than supported", result.message)
            for name in ("claude", "codex", "agy", "kiro"):
                self.assertEqual((providers_dir / f"{name}.json").read_text(), future)
                self.assertTrue((providers_dir / f"{name}.journal.json").is_file())


if __name__ == "__main__":
    unittest.main()
