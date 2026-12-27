from __future__ import annotations

import contextlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from llm_hud import _tomllib as tomllib
from llm_hud.providers import codex_footer as footer
from llm_hud.providers.codex import CodexProvider
from llm_hud.storage import atomic_write_text
from tests.support import Environment


class FooterTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory())).resolve()
        self.config = self.root / "config.toml"
        self.state = self.root / "state" / "providers" / "codex-footer.json"
        self.journal = self.state.with_name("codex-footer.journal.json")
        path = (
            self.root / "test dir" / ("llm-hud.exe" if os.name == "nt" else "llm-hud")
        )
        path.parent.mkdir()
        path.touch(mode=0o755)
        self.launcher = str(path)
        stack.enter_context(
            Environment(
                LLM_HUD_STATE_DIR=str(self.root / "state"),
                LLM_HUD_CODEX_CONFIG=str(self.config),
                LLM_HUD_CODEX_BIN="codex",
            )
        )
        self.probe = stack.enter_context(mock.patch.object(footer, "_check_support"))

    def change(self, action):
        result = footer.codex_footer(action, self.launcher)
        self.assertFalse(result.failed, result.message)
        return result.status

    def parsed(self):
        return tomllib.loads(self.config.read_text(encoding="utf-8"))

    def test_status_and_native_without_previous_change_are_non_destructive(self):
        self.change("status")
        self.assertFalse(self.state.parent.exists())
        self.change("native")
        self.change("restore")
        self.assertFalse(self.config.exists())
        self.assertFalse(self.state.exists())

    def test_repeated_switches_restore_third_party_and_preserve_unrelated_edits(self):
        initial = (
            '# preexisting\r\n[tui]\r\nstatus_line = ["current-dir"]\r\n'
            'status_line_provider = { server = "other", tool = "footer" }\r\n'
            '[mcp_servers.other]\r\ncommand = "unrelated"\r\n'
        ).encode()
        self.config.write_bytes(initial)
        self.change("enable")
        self.assertEqual(self.parsed()["tui"]["status_line_provider"], footer.MCP)
        self.assertEqual(
            self.parsed()["mcp_servers"][footer.SERVER]["args"], ["mcp", "codex"]
        )
        self.assertTrue(CodexProvider().configured()[0])
        self.change("status")
        self.assertNotIn(b"\n", self.config.read_bytes().replace(b"\r\n", b""))
        self.assertNotIn("unrelated", self.state.read_text())
        saved = self.state.read_bytes()
        self.assertEqual(json.loads(saved)["schema"], 1)
        self.assertEqual(self.change("enable"), "skipped")
        self.assertEqual(self.state.read_bytes(), saved)
        self.change("native")
        self.assertNotIn(footer.SERVER, self.parsed()["mcp_servers"])
        self.assertEqual(self.parsed()["tui"]["status_line_provider"], "default")
        self.change("enable")
        with self.config.open("ab") as handle:
            handle.write(b"startup_timeout_sec = 4\r\n")
        self.change("restore")
        expected = tomllib.loads(initial.decode())
        expected["mcp_servers"]["other"]["startup_timeout_sec"] = 4
        self.assertEqual(self.parsed(), expected)
        self.assertTrue(self.config.read_bytes().startswith(b"# preexisting"))
        self.assertFalse(self.state.exists())
        self.assertFalse(self.journal.exists())

    def test_native_and_managed_footer_have_independent_records(self):
        self.config.write_text('model = "test"\n')
        provider = CodexProvider()
        self.assertFalse(provider.install("ignored").failed)
        before = self.config.read_bytes()
        self.change("enable")
        self.assertFalse(provider.install("ignored").failed)
        self.change("restore")
        self.assertEqual(self.config.read_bytes(), before)
        self.assertTrue(provider.configured()[0])
        self.assertFalse(provider.uninstall().failed)
        self.assertEqual(self.parsed()["model"], "test")

    def test_explicit_default_round_trip_drops_redundant_backup(self):
        self.config.write_text('[tui]\nstatus_line_provider = "default"\n')
        original = self.parsed()
        self.change("enable")
        self.change("native")
        self.assertEqual(self.parsed(), original)
        self.assertFalse(self.state.exists())

    def test_foreign_registration_never_overwritten(self):
        self.config.write_text('[mcp_servers.llm-hud]\ncommand = "other"\nargs = []\n')
        original = self.config.read_bytes()
        result = footer.codex_footer("enable", self.launcher)
        self.assertEqual(result.status, "conflict")
        self.assertEqual(original, self.config.read_bytes())
        self.assertFalse(self.state.exists())

    def test_matching_manual_registration_survives_restore(self):
        text = (
            "[mcp_servers.llm-hud]\ncommand = "
            + json.dumps(self.launcher)
            + '\nargs=["mcp","codex"]\n'
        )
        self.config.write_text(text)
        original = self.parsed()
        self.change("enable")
        self.assertIsNone(json.loads(self.state.read_text())["created_server"])
        self.change("native")
        self.assertEqual(self.parsed()["mcp_servers"], original["mcp_servers"])
        self.change("restore")
        self.assertEqual(self.parsed(), original)

    def test_changed_server_or_selection_blocks_writes_and_diagnosis(self):
        self.change("enable")
        installed = self.config.read_bytes()
        saved = self.state.read_bytes()
        for old, new in [(b'"mcp"', b'"changed"'), (b"llm_hud_statusline", b"other")]:
            edited = installed.replace(old, new)
            self.assertNotEqual(edited, installed)
            self.config.write_bytes(edited)
            self.assertFalse(CodexProvider().configured()[0])
            for action in ("status", "restore", "native", "enable"):
                self.assertTrue(footer.codex_footer(action, self.launcher).failed)
                self.assertEqual(self.config.read_bytes(), edited)
                self.assertEqual(self.state.read_bytes(), saved)

    def test_stale_or_foreign_state_blocks_all_changes(self):
        self.change("enable")
        original = self.config.read_bytes()
        record = json.loads(self.state.read_text())
        for override in (
            {"schema": 99},
            {"config_path": str(self.root / "different")},
            {"created_server": {"args": []}},
        ):
            self.state.write_text(json.dumps({**record, **override}))
            for action in ("status", "restore", "native", "enable"):
                self.assertTrue(footer.codex_footer(action, self.launcher).failed)
                self.assertEqual(self.config.read_bytes(), original)

    def test_interrupted_switch_and_restore_recover_original_selection(self):
        self.config.write_text('model = "sample"\n')
        self.change("enable")
        with mock.patch.object(
            footer, "atomic_write_text", side_effect=KeyboardInterrupt
        ):
            with self.assertRaises(KeyboardInterrupt):
                self.change("native")
        self.assertTrue(self.journal.exists())
        self.assertFalse(CodexProvider().configured()[0])
        self.change("restore")
        self.assertEqual(self.parsed(), {"model": "sample"})
        self.assertFalse(self.state.exists())
        self.assertFalse(self.journal.exists())

    def test_retry_after_committed_but_interrupted_enable(self):
        def interrupt(*args, **kwargs):
            atomic_write_text(*args, **kwargs)
            raise KeyboardInterrupt

        with mock.patch.object(footer, "atomic_write_text", side_effect=interrupt):
            with self.assertRaises(KeyboardInterrupt):
                self.change("enable")
        self.assertTrue(self.journal.exists())
        self.change("restore")
        self.assertEqual(self.parsed(), {})
        self.assertFalse(self.state.exists())

    def test_concurrent_change_preserves_foreign_bytes(self):
        def edit(*args, **kwargs):
            self.config.write_text('model = "external"\n')
            atomic_write_text(*args, **kwargs)

        with mock.patch.object(footer, "atomic_write_text", side_effect=edit):
            result = footer.codex_footer("enable", self.launcher)
        self.assertEqual(result.status, "conflict")
        self.assertEqual(self.parsed(), {"model": "external"})
        self.assertFalse(self.state.exists())
        self.assertFalse(self.journal.exists())

    def test_native_commands_respect_future_footer_format(self):
        self.change("enable")
        self.state.write_text('{"schema":99}')
        provider = CodexProvider()
        before = self.config.read_bytes()
        self.assertTrue(provider.install("ignored").failed)
        self.assertTrue(provider.uninstall().failed)
        self.assertEqual(self.config.read_bytes(), before)
        self.assertEqual(self.state.read_text(), '{"schema":99}')

    def test_restore_still_works_without_client(self):
        self.change("enable")
        self.probe.side_effect = ValueError("unsupported CLI")
        before = self.config.read_bytes()
        self.assertTrue(footer.codex_footer("native", self.launcher).failed)
        self.assertEqual(before, self.config.read_bytes())
        with Environment(LLM_HUD_CODEX_BIN=""):
            self.change("restore")
        self.assertEqual(self.parsed(), {})


class SupportTests(unittest.TestCase):
    def test_probe_is_isolated_and_fails_before_any_real_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            config = Path(tmp) / "config.toml"

            def reject(argv, **kwargs):
                probe = Path(kwargs["env"]["CODEX_HOME"]) / "config.toml"
                self.assertNotEqual(probe, config)
                self.assertIn("status_line_provider", probe.read_text())
                self.assertNotIn("mcp_servers", probe.read_text())
                return subprocess.CompletedProcess(argv, 2)

            with (
                Environment(
                    LLM_HUD_STATE_DIR=tmp,
                    LLM_HUD_CODEX_BIN="codex",
                    LLM_HUD_CODEX_CONFIG=str(config),
                ),
                mock.patch.object(subprocess, "run", side_effect=reject),
            ):
                result = footer.codex_footer("enable", "ignored")
            self.assertTrue(result.failed)
            self.assertFalse(config.exists())
            self.assertEqual(list(Path(tmp).iterdir()), [])
