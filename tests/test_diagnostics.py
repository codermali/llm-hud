from __future__ import annotations

import contextlib
import io
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from llm_hud import diagnostics
from llm_hud.cli import build_parser
from llm_hud.codex_app_server import CodexWatchError
from llm_hud.providers.codex import CodexProvider
from tests.support import Environment


class DiagnosticTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        stack.enter_context(
            Environment(
                LLM_HUD_HOME=str(self.root),
                LLM_HUD_STATE_DIR=str(self.root / "state"),
                LLM_HUD_CODEX_CONFIG=str(self.root / "config.toml"),
                LLM_HUD_AGY_SETTINGS=str(self.root / "agy.json"),
                LLM_HUD_KIRO_CONFIG=str(self.root / "kiro.json"),
                LLM_HUD_CLAUDE_SETTINGS=str(self.root / "claude.json"),
                LLM_HUD_CLAUDE_BIN="",
                LLM_HUD_CODEX_BIN="",
                LLM_HUD_AGY_BIN="",
                LLM_HUD_KIRO_BIN="",
                LLM_HUD_KIMI_BIN="",
            )
        )

    def doctor(self, *args):
        options = build_parser().parse_args(["doctor", *args])
        log = io.StringIO()
        with contextlib.redirect_stdout(log), contextlib.redirect_stderr(log):
            code = options.handler(options)
        return code, log.getvalue()

    def test_default_is_offline_and_selection_limits_all_probes(self):
        with (
            Environment(LLM_HUD_CODEX_BIN=sys.executable, LLM_HUD_KIMI_BIN="kimi"),
            (
                mock.patch(
                    "llm_hud.cli._probe_version", return_value=("2.11.1", True, None)
                )
            ) as version,
            mock.patch.object(diagnostics, "live_checks") as live,
        ):
            self.assertEqual(self.doctor("--provider", "kimi")[0], 0)
            version.assert_called_once_with("kimi")
            live.assert_not_called()
        self.assertEqual(self.doctor()[0], 0)
        self.assertEqual(self.doctor("--live")[0], 1)
        self.assertEqual(self.doctor("--provider", "claude")[0], 1)
        self.assertEqual(self.doctor("--provider", "kiro", "--quota")[0], 2)

    def test_codex_config_and_local_mcp_do_not_read_account_by_default(self):
        self.assertFalse(CodexProvider().install("ignored").failed)
        config = self.root / "config.toml"
        original = config.read_bytes()
        with (
            Environment(LLM_HUD_CODEX_BIN=sys.executable),
            mock.patch.object(
                diagnostics,
                "_codex_config",
                return_value=diagnostics.Check("ok", "config passed"),
            ),
            mock.patch("llm_hud.codex_app_server.AppServerClient") as client,
        ):
            code, text = self.doctor("--live", "--provider", "codex")
        client.assert_not_called()
        self.assertEqual(code, 0, text)
        self.assertIn("MCP discovery", text)
        self.assertEqual(original, config.read_bytes())

    def test_renderer_replay_leaves_cache_and_previous_command_alone(self):
        with Environment(LLM_HUD_DELEGATING="", COLUMNS="12"):
            for name in ("agy", "claude"):
                with self.subTest(name=name):
                    self.assertEqual(diagnostics._renderer(name).status, "ok")
        self.assertFalse((self.root / "state").exists())

    def test_kiro_reports_only_managed_override(self):
        config = {"usage": True, "credits": True, "sessionCredits": True}
        with mock.patch.object(
            diagnostics,
            "_run",
            side_effect=[
                json.dumps(config).encode(),
                json.dumps({**config, "credits": False, "internal": "secret"}).encode(),
            ],
        ):
            (check,) = diagnostics.live_checks("kiro", "kiro-cli", quota=False)
        self.assertEqual(check.status, "fail")
        self.assertIn("chat.statusLine.lite.credits", check.message)
        self.assertNotIn("secret", check.message)

    def test_failure_timeout_or_malformed_data_never_print_private_diagnostics(self):
        for cause in (
            subprocess.TimeoutExpired("private", 15),
            OSError("private"),
            ValueError("private"),
            diagnostics.ProbeError("command exited 4"),
        ):
            with (
                self.subTest(cause=type(cause)),
                Environment(LLM_HUD_KIMI_BIN=sys.executable),
                mock.patch.object(diagnostics, "_run", side_effect=cause),
            ):
                code, text = self.doctor("--provider", "kimi", "--live")
                self.assertEqual(code, 1)
                self.assertIn("[fail]", text)
                self.assertNotIn("private", text)

    def test_older_cli_skips_unsupported_checks(self):
        with mock.patch.object(diagnostics, "_run", return_value=b"help") as command:
            self.assertEqual(diagnostics._kimi("kimi").status, "skip")
            self.assertEqual(diagnostics._codex_config("codex").status, "skip")
            self.assertEqual(command.call_count, 2)

    def test_quota_uses_only_the_requested_account_with_redacted_results(self):
        self.assertFalse(CodexProvider().install("ignored").failed)
        with (
            Environment(LLM_HUD_CODEX_BIN=sys.executable),
            mock.patch.object(
                diagnostics,
                "_codex_config",
                return_value=diagnostics.Check("ok", "config"),
            ),
            mock.patch("llm_hud.codex_app_server.AppServerClient") as factory,
        ):
            client = factory.return_value.__enter__.return_value
            client.read_rate_limits.return_value = {
                "rateLimits": {
                    "limitName": "secret",
                    "primary": {"usedPercent": 14, "windowDurationMins": 10080},
                }
            }
            status, output = self.doctor("--quota", "--provider", "codex")
            self.assertEqual(status, 0, output)
            self.assertIn("1 readable", output)
            self.assertNotIn("secret", output)
            self.assertNotIn("14%", output)
            factory.return_value.__exit__.assert_called_once()
            client.read_rate_limits.side_effect = CodexWatchError("private")
            status, output = self.doctor("--quota", "--provider", "codex")
            self.assertEqual(status, 1)
            self.assertNotIn("private", output)
            self.assertEqual(factory.return_value.__exit__.call_count, 2)

    def test_agy_quota_includes_zero_counts_and_skips_unavailable_buckets(self):
        buckets = [
            {"id": "gemini-5h", "remaining_amount": 0},
            {"id": "gemini-weekly", "disabled": True, "remaining_fraction": 0.7},
            {"id": "3p-weekly", "remaining_fraction": 0.7},
        ]
        payload = {"command": {"data": {"groups": [{"buckets": buckets}]}}}
        with mock.patch.object(
            diagnostics, "_run", return_value=json.dumps(payload).encode()
        ):
            result = diagnostics._quota("agy", "agy")
        self.assertIn("2 readable", result.message)
