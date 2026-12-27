"""Regression cases for the 2026-12 client review. All inputs are synthetic."""

from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from llm_hud import _tomllib as tomllib
from llm_hud.cli import build_parser
from llm_hud.providers import provider_by_id
from llm_hud.providers.codex import HUD_ITEMS, CodexProvider
from tests.support import Environment


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        self.config = root / "codex.toml"
        self.settings = root / "claude.json"
        self.records = root / "state" / "providers"
        self.state = self.records / "codex.json"
        env = Environment(
            LLM_HUD_STATE_DIR=str(self.records.parent),
            LLM_HUD_CLAUDE_SETTINGS=str(self.settings),
            LLM_HUD_CODEX_CONFIG=str(self.config),
            LLM_HUD_AGY_SETTINGS=str(root / "agy.json"),
            LLM_HUD_KIRO_CONFIG=str(root / "kiro.json"),
            LLM_HUD_CLAUDE_BIN="",
            LLM_HUD_CODEX_BIN="",
            LLM_HUD_AGY_BIN="",
            LLM_HUD_KIRO_BIN="",
            LLM_HUD_KIMI_BIN="",
        )
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(env)
        self.provider = CodexProvider()

    def cli(self, *argv):
        args = build_parser().parse_args(argv)
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            status = args.handler(args)
        return status, output.getvalue()

    def test_conflict_hint_targets_one_provider_and_preserves_other_backups(self):
        for name in ("claude", "codex", "agy", "kiro"):
            self.assertEqual(
                provider_by_id(name).install("/opt/llm-hud").status, "installed"
            )
        self.settings.write_text('{"statusLine":{"command":"changed"}}')
        status, text = self.cli("uninstall", "--provider", "claude")
        self.assertEqual(status, 1)
        self.assertIn("llm-hud uninstall --provider claude --forget", text)
        self.assertNotIn("uninstall --forget", text)
        self.assertIn(str(self.settings), text)
        self.assertEqual(
            self.cli("uninstall", "--provider", "claude", "--forget")[0], 0
        )
        self.assertFalse((self.records / "claude.json").exists())
        for name in ("codex", "agy", "kiro"):
            self.assertEqual(provider_by_id(name).uninstall().status, "uninstalled")

    def test_forget_requires_an_explicit_scope(self):
        self.assertEqual(self.provider.install("ignored").status, "installed")
        before = self.state.read_bytes()
        self.assertNotEqual(self.cli("uninstall", "--forget")[0], 0)
        self.assertEqual(self.state.read_bytes(), before)
        self.assertEqual(self.cli("uninstall", "--provider", "all", "--forget")[0], 0)
        self.assertFalse(self.state.exists())

    def test_equivalent_toml_layouts_restore_absent_field(self):
        for layout in (
            '[tui]\n"status_line" = {}',
            '["tui"]\nstatus_line = {}',
            "['tui']\n'status_line' = {}",
            '"tui"."status_line" = {}',
            "tui.status_line = {}",
        ):
            with self.subTest(layout=layout):
                self.config.write_text('model = "sample"\n')
                self.assertEqual(self.provider.install("ignored").status, "installed")
                self.config.write_text(
                    'model = "sample"\n' + layout.format(json.dumps(HUD_ITEMS))
                )
                self.assertTrue(self.provider.configured()[0])
                result = self.provider.uninstall()
                self.assertEqual(result.status, "uninstalled", result.message)
                parsed = tomllib.loads(self.config.read_text())
                self.assertNotIn("status_line", parsed.get("tui", {}))
                self.assertEqual(parsed["model"], "sample")
                self.assertFalse(self.state.exists())

    def test_quoted_existing_array_restores_order_and_preserves_additions(self):
        self.config.write_text(
            '["tui"]\n"status_line" = ["git-branch","current-dir"]\n'
        )
        self.assertEqual(self.provider.install("ignored").status, "installed")
        items = [*HUD_ITEMS, "git-branch", "thread-name"]
        self.config.write_text('["tui"]\n"status_line" = ' + json.dumps(items))
        self.assertEqual(self.provider.uninstall().status, "uninstalled")
        self.assertEqual(
            tomllib.loads(self.config.read_text())["tui"]["status_line"],
            ["git-branch", "current-dir", "thread-name"],
        )

    def test_inline_toml_table_fails_closed_before_forgetting_state(self):
        self.assertEqual(self.provider.install("ignored").status, "installed")
        self.config.write_text("tui = {status_line = " + json.dumps(HUD_ITEMS) + "}\n")
        before = (self.config.read_bytes(), self.state.read_bytes())
        self.assertTrue(self.provider.uninstall().failed)
        self.assertEqual((self.config.read_bytes(), self.state.read_bytes()), before)

    def test_missing_executable_does_not_mask_interrupted_or_corrupt_state(self):
        self.records.mkdir(parents=True)
        self.assertEqual(self.cli("doctor")[0], 0)
        for filename in ("claude.journal.json", "codex.json", "agy.json", "kiro.json"):
            with self.subTest(filename=filename):
                record = self.records / filename
                record.write_text("{broken")
                self.assertNotEqual(self.cli("doctor")[0], 0)
                self.assertEqual(record.read_text(), "{broken")
                record.unlink()

    def test_old_cli_is_reported_but_unknown_version_is_not_guessed(self):
        self.assertFalse(self.provider.install("ignored").failed)
        before = self.config.read_bytes()
        with Environment(LLM_HUD_CODEX_BIN=sys.executable):
            for version, code in (
                ("codex-cli 0.98.1", 1),
                ("v0.99.0", 0),
                ("local build", 0),
            ):
                with mock.patch(
                    "llm_hud.cli._probe_version", return_value=(version, True, None)
                ):
                    status, output = self.cli("doctor")
                    self.assertEqual(status, code, output)
                    if code:
                        self.assertIn("0.99.0", output)
        self.assertEqual(self.config.read_bytes(), before)
