from __future__ import annotations

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from llm_hud.cli import build_parser
from llm_hud.providers import PROVIDER_IDS
from tests.support import Environment


class DryRunTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.state = self.root / "state"
        self.config = self.root / "config.toml"
        self.claude = self.root / "claude.json"
        stack.enter_context(
            Environment(
                LLM_HUD_HOME=str(self.root),
                LLM_HUD_STATE_DIR=str(self.state),
                LLM_HUD_COMMAND_PATH=str(self.root / "llm-hud"),
                LLM_HUD_CLAUDE_SETTINGS=str(self.claude),
                LLM_HUD_AGY_SETTINGS=str(self.root / "agy.json"),
                LLM_HUD_CODEX_CONFIG=str(self.config),
                LLM_HUD_KIRO_CONFIG=str(self.root / "kiro.json"),
                **{
                    f"LLM_HUD_{key.upper()}_BIN": sys.executable for key in PROVIDER_IDS
                },
            )
        )

    def files(self):
        return {
            p: (p.stat().st_mtime_ns, p.read_bytes() if p.is_file() else None)
            for p in self.root.rglob("*")
        }

    def invoke(self, *args):
        args = build_parser().parse_args(["install", *args])
        log = io.StringIO()
        before = self.files()
        with contextlib.redirect_stdout(log):
            if args.dry_run:
                with mock.patch(
                    "llm_hud.providers.base.ProviderLock", side_effect=AssertionError
                ):
                    status = args.handler(args)
                self.assertEqual(before, self.files())
            else:
                status = args.handler(args)
        return status, log.getvalue()

    def test_all_providers_no_lock_or_directories_and_rerun(self):
        code, output = self.invoke("--dry-run")
        self.assertEqual(code, 0, output)
        self.assertIn("render claude", output)
        self.assertIn("render agy", output)
        self.assertIn("refreshInterval = 30", output)
        self.assertIn("tui.status_line", output)
        self.assertIn("chat.statusLine.lite.credits", output)
        self.assertIn("[builtin] kimi", output)
        self.assertEqual(output.count("[planned]"), 4)
        self.assertEqual(self.files(), {})
        self.assertEqual(self.invoke()[0], 0)
        code, output = self.invoke("--dry-run")
        self.assertEqual(code, 0, output)
        self.assertEqual(output.count("[unchanged]"), 4)

    def test_does_not_echo_previous_commands_or_unrelated_data(self):
        self.claude.write_text(
            json.dumps(
                {
                    "statusLine": {
                        "type": "command",
                        "command": "echo secret",
                        "refreshInterval": 10,
                    }
                }
            )
        )
        self.config.write_text('model = "secret"\n[tui]\nstatus_line=["git-branch"]\n')
        code, out = self.invoke("--dry-run")
        self.assertEqual(code, 0)
        self.assertNotIn("secret", out)
        self.assertNotIn("refreshInterval = 30", out)
        self.assertIn("preserve original", out)
        self.assertIn("1 existing", out)

    def test_preview_checks_real_conflicts_without_touching_backup(self):
        self.assertEqual(self.invoke("--provider", "codex")[0], 0)
        self.config.write_text('[tui]\nstatus_line = ["other"]\n')
        code, out = self.invoke("--dry-run", "--provider", "codex")
        self.assertEqual(code, 1)
        self.assertIn("[conflict]", out)
        self.assertNotIn("[planned]", out)

    def test_would_not_recover_or_overwrite_pending_journal(self):
        directory = self.state / "providers"
        directory.mkdir(parents=True)
        (directory / "agy.journal.json").write_text("{}")
        code, out = self.invoke("--dry-run")
        self.assertEqual(code, 1)
        self.assertIn("[conflict] agy", out)
        self.assertIn("pending transaction", out)
        self.assertIn("[planned] kiro", out)

    def test_syntax_errors_and_future_schemas_fail_closed(self):
        self.claude.write_text('{"a":true,"a":false}')
        directory = self.state / "providers"
        directory.mkdir(parents=True)
        (directory / "kiro.json").write_text('{"schema":99}')
        self.config.write_text('tui = {status_line=["git-branch"]}\n')
        code, out = self.invoke("--dry-run")
        self.assertEqual(code, 1)
        for name in ("claude", "kiro", "codex"):
            self.assertIn("[error] " + name, out)
        self.assertIn("[planned] agy", out)
