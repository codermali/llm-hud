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

    def test_json_is_one_document_even_for_missing_or_invalid_targets(self):
        for args, expected, issue in (
            ((), 0, None),
            (("--provider", "claude"), 1, None),
            (("--live",), 1, "no_live_target"),
            (("--provider", "kimi", "--quota"), 2, "unsupported_quota"),
        ):
            with self.subTest(args=args):
                code, text = self.doctor("--json", *args)
                report = json.loads(text)
                self.assertEqual(report["schema"], 1)
                self.assertEqual((code, report["healthy"]), (expected, expected == 0))
                self.assertEqual(report["issues"], [issue] if issue else [])
                self.assertNotIn(str(self.root), text)
                if args == ("--provider", "claude"):
                    self.assertEqual(report["providers"][0]["issues"], ["missing_cli"])

    def test_json_redacts_banner_paths_and_bad_config(self):
        private = self.root / "private.json"
        private.write_text('{"supersecret":true}')
        with (
            Environment(LLM_HUD_CONFIG=str(private), LLM_HUD_KIMI_BIN="private-tool"),
            mock.patch(
                "llm_hud.cli._probe_version",
                return_value=("secret v2.11.1 token", True, None),
            ),
            mock.patch.object(diagnostics, "live_checks") as live,
        ):
            code, text = self.doctor("--json", "--provider", "kimi")
            live.assert_not_called()
            self.assertEqual(code, 1)
            for item in ("private", "token", "secret", str(self.root)):
                self.assertNotIn(item, text)
            report = json.loads(text)
            self.assertEqual(report["issues"], ["invalid_display_config"])
            self.assertEqual(report["providers"][0]["version"], "2.11.1")
            self.assertIn("unknown setting", self.doctor("--provider", "kimi")[1])

    def test_json_live_checks_distinguish_skip_and_failure(self):
        self.assertFalse(CodexProvider().install("ignored").failed)
        custom = self.root / "style.json"
        custom.write_text('{"windows":[]}')
        with (
            Environment(LLM_HUD_CONFIG=str(custom), LLM_HUD_CODEX_BIN=sys.executable),
            mock.patch.object(
                diagnostics,
                "_codex_config",
                return_value=diagnostics.Check("skip", "secret"),
            ),
            mock.patch.object(diagnostics, "_quota", side_effect=OSError("private")),
        ):
            code, text = self.doctor("--json", "--quota", "--provider", "codex")
            self.assertEqual(code, 1)
            self.assertNotIn("private", text)
            self.assertNotIn("secret", text)
            data = json.loads(text)
            self.assertTrue(data["quota"] and data["live"])
            self.assertEqual(data["issues"], [])
            result = data["providers"][0]
            self.assertEqual(result["issues"], ["check_failed"])
            self.assertEqual(
                result["checks"],
                [
                    {"id": "config", "status": "skip"},
                    {"id": "mcp", "status": "ok"},
                    {"id": "quota", "status": "fail"},
                ],
            )

    def test_json_distinguishes_version_floor_from_failed_probe(self):
        self.assertFalse(CodexProvider().install("ignored").failed)
        for result, issue, version in (
            (("codex-cli 0.98.0", True, None), "version_too_old", "0.98.0"),
            (("secret 1.2.3", False, "private"), "version_probe_failed", None),
        ):
            with (
                Environment(LLM_HUD_CODEX_BIN=sys.executable),
                mock.patch("llm_hud.cli._probe_version", return_value=result),
            ):
                code, text = self.doctor("--json", "--provider", "codex")
                self.assertEqual(code, 1)
                report = json.loads(text)["providers"][0]
                self.assertEqual(report["minimum_version"], "0.99.0")
                self.assertEqual(report["version"], version)
                self.assertEqual(report["issues"], [issue])
