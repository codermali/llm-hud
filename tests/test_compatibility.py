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
from llm_hud.codex_watch import render_rate_limits
from llm_hud.hud import _display_width
from llm_hud.providers import agy, claude, provider_by_id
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

    def test_doctor_distinguishes_inactive_native_items_from_default(self):
        with Environment(LLM_HUD_CODEX_BIN=sys.executable):
            self.assertEqual(self.provider.install("ignored").status, "installed")
            base = self.config.read_text()
            self.config.write_text(base + 'status_line_provider = "default"\n')
            self.assertEqual(self.cli("doctor")[0], 0)
            custom = 'status_line_provider = {server="other",tool="footer"}\n'
            self.config.write_text(base + custom)
            status, text = self.cli("doctor")
            self.assertNotEqual(status, 0)
            self.assertIn("status_line_provider", text)
            self.assertIn("/statusline", text)
            self.assertEqual(self.provider.uninstall().status, "uninstalled")
            self.assertIn(custom, self.config.read_text())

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

    def test_claude_extra_padding_uses_saved_settings(self):
        self.settings.write_text('{"statusLine":{"padding":3}}')
        self.assertFalse(claude.ClaudeProvider().install("/opt/llm-hud").failed)
        with Environment(COLUMNS="90"):
            output = claude.render(
                json.dumps({"cwd": "/a/" + "b" * 120}).encode(), color=False
            )
        self.assertEqual(_display_width(output), 80)


class PayloadTests(unittest.TestCase):
    def test_third_party_specific_and_shared_periods(self):
        payload = {
            "model": {"id": "claude-sonnet"},
            "quota": {
                "3p-5h": {"remaining_fraction": 0.9},
                "3p-claude-5h": {"disabled": True},
                "3p-weekly": {"remaining_fraction": 0.7},
            },
        }
        self.assertEqual(
            [w.label for w in agy.snapshot_from_payload(payload).windows], ["7d"]
        )
        payload["model"]["display_name"] = "Gemini"
        self.assertFalse(agy.snapshot_from_payload(payload).windows)

    def test_observation_history_is_bounded_and_expires(self):
        with tempfile.TemporaryDirectory() as root, Environment(LLM_HUD_STATE_DIR=root):
            for value in range(10):
                claude._record_observations({"five_hour": (value, None)}, 500 + value)
            record = Path(root) / "observations" / "claude.json"
            self.assertLess(record.stat().st_size, claude.MAX_OBSERVATION_BYTES)
            self.assertEqual(
                len(json.loads(record.read_text())["windows"]["five_hour"]["previous"]),
                5,
            )
            reading = {"five_hour": (9, None)}
            self.assertEqual(claude._record_observations(reading, 600)["five_hour"], 91)
            self.assertEqual(
                claude._record_observations(reading, 700000)["five_hour"], 0
            )

    def test_disabled_or_unknown_specific_bucket_blocks_same_window_fallback(self):
        for entry in ({"disabled": True, "remaining_fraction": 0.8}, {}, None):
            snap = agy.snapshot_from_payload(
                {
                    "model": {"id": "gemini-3.8-flash"},
                    "quota": {
                        "gemini-flash-5h": entry,
                        "gemini-5h": {"remaining_fraction": 0.4},
                        "5h": {"remaining_fraction": 0.1},
                        "gemini-weekly": {"remaining_fraction": 0.7},
                    },
                }
            )
            self.assertEqual([w.label for w in snap.windows], ["7d"])
            self.assertAlmostEqual(snap.windows[0].used, 30)

    def test_ambiguous_specific_buckets_do_not_fall_back_to_parent(self):
        snap = agy.snapshot_from_payload(
            {
                "model": {"id": "gemini-3-flash"},
                "quota": {
                    key: {"remaining_fraction": 0.2}
                    for key in ("gemini-3-5h", "gemini-flash-5h", "gemini-5h")
                },
            }
        )
        self.assertEqual(snap.windows, ())

    def test_counted_quota_is_not_a_percentage_or_a_parent_window(self):
        for n in (0, 7):
            output = agy.render_footer(
                {
                    "model": {"id": "gemini-3-flash"},
                    "quota": {
                        "gemini-flash-5h": {"remaining_amount": n},
                        "gemini-5h": {"remaining_fraction": 0.4},
                    },
                },
                color=False,
            )
            self.assertIn(f"{n} left", output)
            self.assertNotIn("%", output)

    def test_spend_limit_keeps_overage(self):
        output = claude.render_footer(
            {
                "rate_limits": {
                    "spend_limit": {"used_percentage": 123, "resets_at": 4102444800}
                }
            },
            color=False,
        )
        self.assertIn("spend", output)
        self.assertIn("123% used", output)

    def test_claude_width_includes_both_margins(self):
        payload = {
            "model": {"display_name": "Opus"},
            "context_window": {"remaining_percentage": 82},
            "rate_limits": {
                "five_hour": {"used_percentage": 24},
                "seven_day": {"used_percentage": 41},
            },
        }
        for cols in (24, 40, 88, 89, 90):
            with Environment(COLUMNS=str(cols)):
                output = claude.render_footer(payload, color=False)
            self.assertIn("82% left", output)
            self.assertIn("41% used", output)
            self.assertTrue(
                all(_display_width(line) <= cols - 4 for line in output.splitlines()),
                (cols, output),
            )

    def test_alternating_session_values_do_not_refresh_old_observations(self):
        with tempfile.TemporaryDirectory() as root, Environment(LLM_HUD_STATE_DIR=root):
            a = {"five_hour": (24, 2000)}
            b = {"five_hour": (32, 2000)}
            claude._record_observations(a, 500)
            claude._record_observations(b, 980)
            self.assertEqual(claude._record_observations(a, 982)["five_hour"], 482)

    def test_codex_duration_can_be_null_or_missing(self):
        output = render_rate_limits(
            {
                "rateLimits": {
                    "primary": {"usedPercent": 21, "windowDurationMins": None},
                    "secondary": {"usedPercent": 17},
                }
            },
            color=False,
        )
        self.assertIn("21% used", output)
        self.assertIn("17% used", output)
        self.assertNotIn("5h", output)
        self.assertNotIn("7d", output)
