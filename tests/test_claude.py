from __future__ import annotations

import json
import math
import os
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import llm_hud.providers.claude as claude_module
from llm_hud.providers.claude import ClaudeProvider, _is_llm_hud_command, render
from tests.support import Environment


class ClaudeProviderTests(unittest.TestCase):
    def test_persistent_metrics_include_context_and_quota(self):
        self.assertEqual(
            ClaudeProvider.capabilities.persistent_metrics,
            ("model", "cwd", "context", "quota"),
        )

    def test_non_finite_and_boolean_usage_values_are_ignored(self):
        for value in (True, False, math.nan, math.inf, -math.inf):
            with self.subTest(value=value):
                snapshot = claude_module.snapshot_from_payload(
                    {
                        "rate_limits": {
                            "five_hour": {
                                "used_percentage": value,
                                "resets_at": value,
                            }
                        }
                    }
                )
                self.assertIsNone(snapshot.windows[0].used)
                self.assertIsNone(snapshot.windows[0].resets_at)

    def test_command_detection_requires_an_exact_renderer_argv(self):
        accepted = (
            "llm-hud render claude",
            "/opt/tools/llm-hud render claude",
            "'/path with spaces/llm-hud' render claude",
        )
        self_variants = (
            "llm-hud render claude --no-color",
            "llm-hud render --no-color claude",
            "python3 -m llm_hud render claude --no-color",
            "NO_COLOR=1 llm-hud render claude",
        )
        rejected = (
            "not-llm-hud render claude",
            "echo llm-hud render claude",
            "llm-hud render claude --extra",
            "llm-hud render claude2",
            "'llm-hud render claude",
        )
        for command in accepted:
            with self.subTest(command=command):
                self.assertTrue(_is_llm_hud_command(command))
                self.assertTrue(
                    claude_module._is_any_llm_hud_render_command(command)
                )
        for command in self_variants:
            with self.subTest(self_variant=command):
                self.assertFalse(_is_llm_hud_command(command))
                self.assertTrue(
                    claude_module._is_any_llm_hud_render_command(command)
                )
        for command in rejected:
            with self.subTest(command=command):
                self.assertFalse(_is_llm_hud_command(command))

        custom = "'/custom path/hud-launcher' render claude"
        self.assertTrue(
            _is_llm_hud_command(custom, installed_command=custom)
        )

    def test_install_render_and_uninstall(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            state = root / "state"
            with Environment(
                LLM_HUD_HOME=str(root),
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(state),
                COLUMNS=None,
            ):
                provider = ClaudeProvider()
                result = provider.install("/opt/llm-hud")
                self.assertEqual(result.status, "installed")
                configured = json.loads(settings.read_text())
                self.assertEqual(
                    configured["statusLine"]["command"],
                    "/opt/llm-hud render claude",
                )
                self.assertEqual(
                    configured["statusLine"]["refreshInterval"],
                    claude_module.DEFAULT_REFRESH_INTERVAL,
                )
                installation_state = json.loads(
                    (state / "providers" / "claude.json").read_text()
                )
                self.assertEqual(installation_state["schema"], 2)
                self.assertEqual(
                    installation_state["installed_status_line"],
                    configured["statusLine"],
                )

                raw = json.dumps(
                    {
                        "model": {"display_name": "Opus"},
                        "workspace": {"current_dir": str(root / "project")},
                        "rate_limits": {
                            "five_hour": {"used_percentage": 24},
                            "seven_day": {"used_percentage": 41},
                        },
                    }
                ).encode()
                self.assertEqual(
                    render(raw, color=False),
                    "Claude · Opus · ~/project\n"
                    "5h  ██░░░░░░░░   24% used    7d  ████░░░░░░   41% used",
                )

                self.assertEqual(provider.install("/opt/llm-hud").status, "installed")
                self.assertEqual(provider.uninstall().status, "uninstalled")
                self.assertNotIn("statusLine", json.loads(settings.read_text()))

    def test_existing_status_line_is_delegated_and_restored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            settings.write_text(
                json.dumps(
                    {
                        "theme": "dark",
                        "statusLine": {
                            "type": "command",
                            "command": "printf existing",
                            "padding": 2,
                            "refreshInterval": 5,
                        },
                    }
                )
            )
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
                COLUMNS=None,
            ):
                provider = ClaudeProvider()
                provider.install("/opt/llm-hud")
                configured = json.loads(settings.read_text())["statusLine"]
                self.assertEqual(configured["padding"], 2)
                self.assertEqual(configured["refreshInterval"], 5)
                output = render(b'{"model":{"display_name":"Sonnet"}}', color=False)
                self.assertEqual(output, "existing\nClaude · Sonnet")
                provider.uninstall()
                restored = json.loads(settings.read_text())
                self.assertEqual(restored["theme"], "dark")
                self.assertEqual(restored["statusLine"]["command"], "printf existing")
                self.assertEqual(restored["statusLine"]["refreshInterval"], 5)

    def test_substring_lookalike_command_is_treated_as_user_configuration(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            lookalike = "printf 'llm-hud render claude'"
            settings.write_text(
                json.dumps(
                    {"statusLine": {"type": "command", "command": lookalike}}
                )
            )
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = ClaudeProvider()
                provider.install("/opt/llm-hud")
                state = json.loads(
                    (root / "state" / "providers" / "claude.json").read_text()
                )
                self.assertEqual(
                    state["original_status_line"]["command"], lookalike
                )
                provider.uninstall()

            self.assertEqual(
                json.loads(settings.read_text())["statusLine"]["command"], lookalike
            )

    def test_install_preserves_settings_file_permissions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            settings.write_text("{}")
            os.chmod(settings, 0o644)
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                ClaudeProvider().install("/opt/llm-hud")
                if os.name != "nt":
                    self.assertEqual(stat.S_IMODE(settings.stat().st_mode), 0o644)

    def test_install_shell_quotes_the_renderer_path(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            command_path = root / "bin with space" / "llm-hud's"
            command_path.parent.mkdir()
            command_path.write_text("#!/bin/sh\nprintf '%s' quoted\n")
            os.chmod(command_path, 0o755)
            settings = root / "settings.json"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                result = ClaudeProvider().install(str(command_path))

            self.assertEqual(result.status, "installed")
            configured = json.loads(settings.read_text())
            command = configured["statusLine"]["command"]
            invocation: str | list[str] = command
            use_shell = True
            if os.name == "nt":
                bash = shutil.which("bash")
                self.assertIsNotNone(bash)
                invocation = [bash or "bash", "-c", command]
                use_shell = False
            completed = subprocess.run(
                invocation,
                shell=use_shell,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            self.assertEqual(completed.stdout, "quoted")

    def test_windows_status_line_command_uses_git_bash_paths(self):
        with mock.patch.object(claude_module.os, "name", "nt"):
            command = claude_module._status_line_command(
                r"C:\Users\A User\bin\llm-hud"
            )

        self.assertEqual(command, "'C:/Users/A User/bin/llm-hud' render claude")

    def test_windows_delegation_runs_the_original_command_in_git_bash(self):
        process = mock.Mock()
        process.communicate.return_value = (b"existing\r\n", None)
        state = {
            "original_status_line": {
                "type": "command",
                "command": "printf existing",
            }
        }
        bash = r"C:\Program Files\Git\bin\bash.exe"
        with (
            mock.patch.object(claude_module.os, "name", "nt"),
            mock.patch.object(claude_module.shutil, "which", return_value=bash),
            mock.patch.object(
                claude_module.subprocess, "Popen", return_value=process
            ) as popen,
        ):
            output = claude_module._delegate_output(b"{}", state)

        self.assertEqual(output, "existing")
        popen.assert_called_once_with(
            [bash, "-c", "printf existing"],
            shell=False,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={**os.environ, "LLM_HUD_DELEGATING": "1"},
        )
        process.communicate.assert_called_once_with(input=b"{}", timeout=5.0)

    def test_windows_delegation_fails_softly_without_git_bash(self):
        state = {
            "original_status_line": {
                "type": "command",
                "command": "printf existing",
            }
        }
        with (
            mock.patch.object(claude_module.os, "name", "nt"),
            mock.patch.object(claude_module.shutil, "which", return_value=None),
            mock.patch.object(claude_module.subprocess, "Popen") as popen,
        ):
            output = claude_module._delegate_output(b"{}", state)

        self.assertEqual(output, "")
        popen.assert_not_called()

    @unittest.skipIf(os.name == "nt", "POSIX process groups")
    def test_timed_out_delegation_kills_the_whole_process_tree(self):
        # Killing only the shell wrapper would orphan the user's actual
        # status-line program, leaking one process per render tick.
        with tempfile.TemporaryDirectory() as directory:
            pid_file = Path(directory) / "pid"
            state = {
                "original_status_line": {
                    "type": "command",
                    "command": (
                        f"/bin/sh -c 'echo $$ > {shlex.quote(str(pid_file))}; "
                        "exec sleep 30'"
                    ),
                }
            }
            output = claude_module._delegate_output(b"{}", state, timeout=0.5)
            self.assertEqual(output, "")
            self.assertTrue(pid_file.is_file())
            grandchild = int(pid_file.read_text())
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                try:
                    os.kill(grandchild, 0)
                except ProcessLookupError:
                    break
                time.sleep(0.05)
            else:
                os.kill(grandchild, signal.SIGKILL)
                self.fail("delegated grandchild survived the timeout")

    def test_reinstall_after_forget_recognizes_a_custom_launcher_name(self):
        # A custom LLM_HUD_COMMAND_PATH basename is only recognizable through
        # installed_command; recording our own renderer as the "original"
        # would delegate every render to itself recursively.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            settings.write_text("{}")
            custom = str(root / "bin" / "hud")
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = ClaudeProvider()
                self.assertEqual(provider.install(custom).status, "installed")
                self.assertEqual(provider.forget().status, "forgotten")
                self.assertEqual(provider.install(custom).status, "installed")
                state = json.loads(
                    (root / "state" / "providers" / "claude.json").read_text()
                )
                self.assertFalse(state["original_present"])
                self.assertIsNone(state["original_status_line"])

    def test_delegation_never_reexecutes_the_installed_renderer(self):
        command = shlex.join(("/opt/custom/hud", "render", "claude"))
        state = {
            "original_status_line": {"type": "command", "command": command},
            "installed_command": command,
        }
        with mock.patch.object(claude_module.subprocess, "Popen") as popen:
            output = claude_module._delegate_output(b"{}", state)

        self.assertEqual(output, "")
        popen.assert_not_called()

    def test_bom_settings_report_the_bom_instead_of_a_parse_error(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            original = "\ufeff{}".encode("utf-8")
            settings.write_bytes(original)
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                result = ClaudeProvider().install("/opt/llm-hud")
            self.assertEqual(result.status, "error")
            self.assertIn("byte order mark", result.message)
            self.assertEqual(settings.read_bytes(), original)

    def test_uninstall_does_not_replace_later_user_change(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = ClaudeProvider()
                provider.install("/opt/llm-hud")
                payload = json.loads(settings.read_text())
                payload["statusLine"]["command"] = "my-new-footer"
                settings.write_text(json.dumps(payload))
                result = provider.uninstall()
                self.assertEqual(result.status, "conflict")
                self.assertIn("--forget", result.message)
                self.assertEqual(
                    json.loads(settings.read_text())["statusLine"]["command"],
                    "my-new-footer",
                )

    def test_install_rejects_a_settings_edit_observed_before_replace(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            settings.write_text('{"theme":"light"}\n')
            providers_dir = root / "state" / "providers"
            state_path = providers_dir / "claude.json"
            external = {"theme": "dark", "external_edit": True}
            original_write = claude_module.atomic_write_provider_state

            def write_state(path, payload):
                original_write(path, payload)
                if path == state_path:
                    settings.write_text(json.dumps(external))

            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                with mock.patch(
                    "llm_hud.providers.claude.atomic_write_provider_state",
                    side_effect=write_state,
                ):
                    result = ClaudeProvider().install("/opt/llm-hud")

            self.assertEqual(result.status, "conflict")
            self.assertIn("retry", result.message)
            self.assertEqual(json.loads(settings.read_text()), external)
            self.assertFalse(state_path.exists())
            self.assertFalse((providers_dir / "claude.journal.json").exists())

    def test_uninstall_rejects_a_settings_edit_observed_before_replace(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            providers_dir = root / "state" / "providers"
            journal_path = providers_dir / "claude.journal.json"
            original_write = claude_module.atomic_write_provider_state
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = ClaudeProvider()
                self.assertEqual(
                    provider.install("/opt/llm-hud").status, "installed"
                )

                def write_journal(path, payload):
                    original_write(path, payload)
                    if path == journal_path:
                        concurrent = json.loads(settings.read_text())
                        concurrent["external_edit"] = True
                        settings.write_text(json.dumps(concurrent))

                with mock.patch(
                    "llm_hud.providers.claude.atomic_write_provider_state",
                    side_effect=write_journal,
                ):
                    result = provider.uninstall()

            current = json.loads(settings.read_text())
            self.assertEqual(result.status, "conflict")
            self.assertTrue(current["external_edit"])
            self.assertIn("statusLine", current)
            self.assertTrue((providers_dir / "claude.json").exists())
            self.assertFalse(journal_path.exists())

    def test_restored_settings_change_before_state_cleanup_keeps_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            original = {
                "statusLine": {
                    "type": "command",
                    "command": "printf prior",
                }
            }
            settings.write_text(json.dumps(original))
            state_path = root / "state" / "providers" / "claude.json"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = ClaudeProvider()
                self.assertEqual(
                    provider.install("/opt/llm-hud").status, "installed"
                )
                installed = settings.read_bytes()
                settings.write_text(json.dumps(original))
                validate_snapshot = claude_module.validate_text_snapshot

                def restore_hud_then_validate(path, **kwargs):
                    settings.write_bytes(installed)
                    return validate_snapshot(path, **kwargs)

                with mock.patch(
                    "llm_hud.providers.claude.validate_text_snapshot",
                    side_effect=restore_hud_then_validate,
                ):
                    result = provider.uninstall()

            self.assertEqual(result.status, "conflict")
            self.assertIn("retry", result.message)
            self.assertTrue(state_path.exists())
            self.assertEqual(
                json.loads(settings.read_text())["statusLine"]["command"],
                "/opt/llm-hud render claude",
            )

    def test_uninstall_does_not_replace_a_later_non_command_change(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            settings.write_text(
                json.dumps(
                    {
                        "statusLine": {
                            "type": "command",
                            "command": "printf prior",
                            "padding": 2,
                        }
                    }
                )
            )
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = ClaudeProvider()
                provider.install("/opt/llm-hud")
                payload = json.loads(settings.read_text())
                payload["statusLine"]["padding"] = 9
                settings.write_text(json.dumps(payload))

                reinstall = provider.install("/opt/llm-hud")
                result = provider.uninstall()

            self.assertEqual(reinstall.status, "conflict")
            self.assertEqual(result.status, "conflict")
            self.assertEqual(json.loads(settings.read_text())["statusLine"]["padding"], 9)

    def test_deleting_the_status_line_heals_on_reinstall_and_uninstall(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            state_path = root / "state" / "providers" / "claude.json"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = ClaudeProvider()
                provider.install("/opt/llm-hud")
                settings.write_text("{}")  # the user removed the statusLine
                self.assertEqual(provider.install("/opt/llm-hud").status, "installed")
                self.assertEqual(
                    json.loads(settings.read_text())["statusLine"]["command"],
                    "/opt/llm-hud render claude",
                )

                settings.write_text("{}")  # removed again
                self.assertEqual(provider.uninstall().status, "uninstalled")
                self.assertFalse(state_path.exists())
                self.assertEqual(json.loads(settings.read_text()), {})

    def test_crash_between_state_and_settings_writes_is_recovered(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            providers_dir = root / "state" / "providers"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = ClaudeProvider()
                # Crash after the journal and state writes, before settings.
                with mock.patch(
                    "llm_hud.providers.claude.atomic_write_json",
                    side_effect=KeyboardInterrupt,
                ):
                    with self.assertRaises(KeyboardInterrupt):
                        provider.install("/opt/llm-hud")
                self.assertTrue((providers_dir / "claude.journal.json").exists())
                self.assertFalse(settings.exists())

                # The next install recovers the journal and completes.
                self.assertEqual(provider.install("/opt/llm-hud").status, "installed")
                self.assertFalse((providers_dir / "claude.journal.json").exists())
                self.assertEqual(
                    json.loads(settings.read_text())["statusLine"]["command"],
                    "/opt/llm-hud render claude",
                )
                state = json.loads((providers_dir / "claude.json").read_text())
                self.assertFalse(state["original_present"])

                self.assertEqual(provider.uninstall().status, "uninstalled")
                self.assertNotIn("statusLine", json.loads(settings.read_text()))

    def test_crash_during_uninstall_restore_is_recovered(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            providers_dir = root / "state" / "providers"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = ClaudeProvider()
                provider.install("/opt/llm-hud")
                installed_settings = settings.read_text()

                # Crash after the uninstall journal, before the restore write.
                with mock.patch(
                    "llm_hud.providers.claude.atomic_write_json",
                    side_effect=KeyboardInterrupt,
                ):
                    with self.assertRaises(KeyboardInterrupt):
                        provider.uninstall()
                self.assertTrue((providers_dir / "claude.journal.json").exists())
                self.assertEqual(settings.read_text(), installed_settings)

                # The next uninstall aborts the stale journal, then completes.
                self.assertEqual(provider.uninstall().status, "uninstalled")
                self.assertFalse((providers_dir / "claude.journal.json").exists())
                self.assertFalse((providers_dir / "claude.json").exists())
                self.assertNotIn("statusLine", json.loads(settings.read_text()))

    def test_completed_but_unfinalized_uninstall_is_committed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            providers_dir = root / "state" / "providers"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = ClaudeProvider()
                provider.install("/opt/llm-hud")
                state = json.loads((providers_dir / "claude.json").read_text())
                # Simulate a crash after the settings restore but before the
                # state and journal cleanup.
                settings.write_text("{}")
                (providers_dir / "claude.journal.json").write_text(
                    json.dumps(
                        {
                            "schema": 1,
                            "op": "uninstall",
                            "previous_state": state,
                            "pending_state": None,
                        }
                    )
                )

                result = provider.uninstall()
                self.assertEqual(result.status, "skipped")
                self.assertEqual(result.message, "no installation state")
                self.assertFalse((providers_dir / "claude.journal.json").exists())
                self.assertFalse((providers_dir / "claude.json").exists())

    def test_forget_abandons_state_without_touching_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            state_path = root / "state" / "providers" / "claude.json"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = ClaudeProvider()
                provider.install("/opt/llm-hud")
                configured = settings.read_text()
                self.assertEqual(provider.forget().status, "forgotten")
                self.assertFalse(state_path.exists())
                self.assertEqual(settings.read_text(), configured)
                self.assertEqual(provider.forget().status, "skipped")

    def test_forget_discloses_a_removed_transaction_journal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            providers_dir = root / "state" / "providers"
            journal_path = providers_dir / "claude.journal.json"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = ClaudeProvider()

                # A stale journal without state: the crash window between an
                # uninstall's settings restore and its state cleanup.
                providers_dir.mkdir(parents=True)
                journal_path.write_text("{}")
                result = provider.forget()
                self.assertEqual(result.status, "forgotten")
                self.assertIn("interrupted transaction journal", result.message)
                self.assertIn("no installation state", result.message)
                self.assertFalse(journal_path.exists())
                self.assertEqual(provider.forget().status, "skipped")

                # State plus a stale journal: both removals are disclosed.
                provider.install("/opt/llm-hud")
                journal_path.write_text("{}")
                result = provider.forget()
                self.assertEqual(result.status, "forgotten")
                self.assertIn("abandoned installation state", result.message)
                self.assertIn("interrupted transaction journal", result.message)
                self.assertFalse(journal_path.exists())

                # Without a journal the message stays unchanged.
                provider.install("/opt/llm-hud")
                result = provider.forget()
                self.assertEqual(result.status, "forgotten")
                self.assertNotIn("journal", result.message)

    def test_schema_one_state_is_safely_reconstructed_on_uninstall(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            settings.write_text(
                json.dumps(
                    {
                        "statusLine": {
                            "type": "command",
                            "command": "printf prior",
                            "padding": 2,
                        }
                    }
                )
            )
            state_dir = root / "state"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(state_dir),
            ):
                provider = ClaudeProvider()
                provider.install("/opt/llm-hud")
                state_path = state_dir / "providers" / "claude.json"
                state = json.loads(state_path.read_text())
                state["schema"] = 1
                state.pop("installed_status_line")
                state_path.write_text(json.dumps(state))
                # A schema-1 install came from a release that stripped
                # refreshInterval, so its settings never carried one either.
                # Reconstruction is only deterministic against the config that
                # release would actually have written.
                live = json.loads(settings.read_text())
                live["statusLine"].pop("refreshInterval", None)
                settings.write_text(json.dumps(live))

                result = provider.uninstall()

            self.assertEqual(result.status, "uninstalled")
            restored = json.loads(settings.read_text())
            self.assertEqual(restored["statusLine"]["command"], "printf prior")
            self.assertEqual(restored["statusLine"]["padding"], 2)

    def test_corrupt_state_blocks_install_without_touching_settings(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            settings.write_text('{"theme": "dark"}\n')
            state_path = root / "state" / "providers" / "claude.json"
            state_path.parent.mkdir(parents=True)
            state_path.write_text("{broken")
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                result = ClaudeProvider().install("/opt/llm-hud")

            self.assertEqual(result.status, "error")
            self.assertIn("invalid installation state", result.message)
            self.assertEqual(settings.read_text(), '{"theme": "dark"}\n')
            self.assertEqual(state_path.read_text(), "{broken")

    def test_incomplete_state_blocks_install_without_being_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            settings.write_text("{}\n")
            state_path = root / "state" / "providers" / "claude.json"
            state_path.parent.mkdir(parents=True)
            incomplete = {
                "schema": 2,
                "settings_path": str(settings),
                "original_present": False,
                "original_status_line": None,
                "installed_command": "/opt/llm-hud render claude",
                "installed_status_line": {"type": "command", "command": "wrong"},
            }
            state_path.write_text(json.dumps(incomplete))
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                result = ClaudeProvider().install("/opt/llm-hud")

            self.assertEqual(result.status, "error")
            self.assertIn("inconsistent", result.message)
            self.assertEqual(json.loads(state_path.read_text()), incomplete)

    def test_future_state_schema_blocks_uninstall(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            state_dir = root / "state"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(state_dir),
            ):
                provider = ClaudeProvider()
                provider.install("/opt/llm-hud")
                before = settings.read_text()
                state_path = state_dir / "providers" / "claude.json"
                state = json.loads(state_path.read_text())
                state["schema"] = 999
                state_path.write_text(json.dumps(state))
                result = provider.uninstall()

            self.assertEqual(result.status, "error")
            self.assertIn("newer than supported", result.message)
            self.assertEqual(settings.read_text(), before)
            self.assertEqual(json.loads(state_path.read_text())["schema"], 999)

    def test_state_for_another_settings_file_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first.json"
            second = root / "second.json"
            state_dir = root / "state"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(first),
                LLM_HUD_STATE_DIR=str(state_dir),
            ):
                ClaudeProvider().install("/opt/llm-hud")
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(second),
                LLM_HUD_STATE_DIR=str(state_dir),
            ):
                result = ClaudeProvider().install("/opt/llm-hud")

            self.assertEqual(result.status, "error")
            self.assertIn("not current path", result.message)
            self.assertFalse(second.exists())

    def test_render_ignores_invalid_state_and_still_outputs_hud(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_path = root / "state" / "providers" / "claude.json"
            state_path.parent.mkdir(parents=True)
            state_path.write_text("invalid")
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(root / "settings.json"),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                output = render(b'{"model":{"display_name":"Opus"}}', color=False)

            self.assertEqual(output, "Claude · Opus")

    def test_delegation_refuses_llm_hud_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stub = root / "llm-hud"
            stub.write_text("#!/bin/sh\necho RECURSION\n")
            os.chmod(stub, 0o755)
            settings = root / "settings.json"
            command = "/opt/llm-hud render claude"
            installed = {"type": "command", "command": command}
            settings.write_text(json.dumps({"statusLine": installed}))
            state_dir = root / "state" / "providers"
            state_dir.mkdir(parents=True)
            state = {
                "schema": 2,
                "settings_path": str(settings.resolve()),
                "original_present": True,
                "original_status_line": {
                    "type": "command",
                    "command": f"'{stub}' render claude",
                },
                "installed_command": command,
                "installed_status_line": installed,
            }
            (state_dir / "claude.json").write_text(json.dumps(state))
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
                COLUMNS=None,
            ):
                output = render(b'{"model":{"display_name":"Opus"}}', color=False)

            self.assertNotIn("RECURSION", output)
            self.assertEqual(output, "Claude · Opus")

    def test_claude_config_dir_locates_settings(self):
        from llm_hud.paths import claude_settings_path

        with tempfile.TemporaryDirectory() as directory:
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=None, CLAUDE_CONFIG_DIR=directory
            ):
                self.assertEqual(
                    claude_settings_path(), Path(directory) / "settings.json"
                )

    def test_doctor_reports_an_interrupted_transaction(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            providers_dir = root / "state" / "providers"
            providers_dir.mkdir(parents=True)
            (providers_dir / "claude.journal.json").write_text("{}")
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(root / "settings.json"),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                configured, detail = ClaudeProvider().configured()

            self.assertFalse(configured)
            self.assertIn("interrupted transaction journal", detail)

    def test_absent_rate_limit_data_renders_no_usage_row(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = {
                "LLM_HUD_CLAUDE_SETTINGS": str(root / "settings.json"),
                "LLM_HUD_STATE_DIR": str(root / "state"),
                "COLUMNS": None,
            }
            with Environment(**base):
                self.assertEqual(
                    render(b'{"model":{"display_name":"Opus"}}', color=False),
                    "Claude · Opus",
                )
                partial = json.dumps(
                    {
                        "model": {"display_name": "Opus"},
                        "rate_limits": {"seven_day": {"used_percentage": 41}},
                    }
                ).encode()
                self.assertEqual(
                    render(partial, color=False),
                    "Claude · Opus\n7d  ████░░░░░░   41% used",
                )
                empty_window = json.dumps(
                    {
                        "model": {"display_name": "Opus"},
                        "rate_limits": {"five_hour": {}},
                    }
                ).encode()
                self.assertEqual(
                    render(empty_window, color=False),
                    "Claude · Opus\n5h  ░░░░░░░░░░    --",
                )

    def test_terminal_width_comes_from_the_columns_variable(self):
        raw = json.dumps(
            {
                "model": {"display_name": "Opus"},
                "rate_limits": {
                    "five_hour": {"used_percentage": 24},
                    "seven_day": {"used_percentage": 41},
                },
            }
        ).encode()
        wide = (
            "Claude · Opus\n"
            "5h  ██░░░░░░░░   24% used    7d  ████░░░░░░   41% used"
        )
        narrow = (
            "Claude · Opus\n"
            "5h  ██░░░░░░░░   24% used\n"
            "7d  ████░░░░░░   41% used"
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            base = {
                "LLM_HUD_CLAUDE_SETTINGS": str(root / "settings.json"),
                "LLM_HUD_STATE_DIR": str(root / "state"),
            }
            with Environment(**base, COLUMNS="60"):
                self.assertEqual(render(raw, color=False), wide)
            with Environment(**base, COLUMNS="50"):
                self.assertEqual(render(raw, color=False), narrow)
            with Environment(**base, COLUMNS="not-a-number"):
                fallback = json.loads(raw)
                fallback["terminal"] = {"columns": 50}
                self.assertEqual(
                    render(json.dumps(fallback).encode(), color=False), narrow
                )
            with Environment(**base, COLUMNS=None):
                self.assertEqual(render(raw, color=False), wide)

    def test_install_and_uninstall_preserve_a_relative_settings_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "dotfiles" / "claude.json"
            target.parent.mkdir()
            original = {"theme": "dark"}
            target.write_text(json.dumps(original))
            os.chmod(target, 0o640)
            settings = root / "settings.json"
            settings.symlink_to(Path("dotfiles") / "claude.json")
            state_dir = root / "state"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(state_dir),
            ):
                provider = ClaudeProvider()
                self.assertEqual(provider.install("/opt/llm-hud").status, "installed")
                self.assertTrue(settings.is_symlink())
                self.assertIn("statusLine", json.loads(target.read_text()))
                state = json.loads(
                    (state_dir / "providers" / "claude.json").read_text()
                )
                self.assertEqual(state["settings_path"], str(target.resolve()))
                self.assertEqual(provider.uninstall().status, "uninstalled")

            self.assertTrue(settings.is_symlink())
            self.assertEqual(json.loads(target.read_text()), original)
            if os.name != "nt":
                self.assertEqual(stat.S_IMODE(target.stat().st_mode), 0o640)

    def test_retargeted_settings_symlink_is_not_restored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first = root / "first.json"
            first.write_text("{}")
            settings = root / "settings.json"
            settings.symlink_to("first.json")
            state_dir = root / "state"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(state_dir),
            ):
                provider = ClaudeProvider()
                provider.install("/opt/llm-hud")
                second = root / "second.json"
                second.write_text(first.read_text())
                settings.unlink()
                settings.symlink_to("second.json")
                before = second.read_text()
                result = provider.uninstall()

            self.assertEqual(result.status, "error")
            self.assertIn("not current path", result.message)
            self.assertEqual(second.read_text(), before)

    def test_dangling_settings_symlink_does_not_create_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            settings.symlink_to("missing.json")
            state_dir = root / "state"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(state_dir),
            ):
                result = ClaudeProvider().install("/opt/llm-hud")

            self.assertEqual(result.status, "error")
            self.assertTrue(settings.is_symlink())
            self.assertFalse((state_dir / "providers" / "claude.json").exists())

    def test_failed_settings_write_rolls_back_new_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state_dir = root / "state"
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(root / "settings.json"),
                LLM_HUD_STATE_DIR=str(state_dir),
            ):
                with mock.patch(
                    "llm_hud.providers.claude.atomic_write_json",
                    side_effect=OSError("simulated settings failure"),
                ):
                    result = ClaudeProvider().install("/opt/llm-hud")

            self.assertEqual(result.status, "error")
            self.assertIn("simulated settings failure", result.message)
            self.assertFalse((state_dir / "providers" / "claude.json").exists())

    def test_configured_accepts_a_state_owned_custom_launcher_name(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            launcher = root / "custom launcher"
            launcher.write_text("#!/bin/sh\nexit 0\n")
            os.chmod(launcher, 0o755)
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(root / "settings.json"),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = ClaudeProvider()
                provider.install(str(launcher))
                configured, detail = provider.configured()

            self.assertTrue(configured, detail)
            self.assertIn("executable", detail)

    def test_configured_reports_a_missing_or_non_executable_launcher(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            launcher = root / "llm-hud"
            launcher.write_text("#!/bin/sh\nexit 0\n")
            os.chmod(launcher, 0o755)
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(root / "settings.json"),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = ClaudeProvider()
                provider.install(str(launcher))
                os.chmod(launcher, 0o644)
                configured, detail = provider.configured()
                if os.name == "nt":
                    self.assertTrue(configured, detail)
                else:
                    self.assertFalse(configured)
                    self.assertIn("not executable", detail)

                launcher.unlink()
                configured, detail = provider.configured()
                self.assertFalse(configured)
                self.assertIn("does not exist", detail)

    def test_configured_requires_restoration_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            launcher = root / "llm-hud"
            launcher.write_text("#!/bin/sh\nexit 0\n")
            os.chmod(launcher, 0o755)
            settings = root / "settings.json"
            settings.write_text(
                json.dumps(
                    {
                        "statusLine": {
                            "type": "command",
                            "command": claude_module._status_line_command(str(launcher)),
                        }
                    }
                )
            )
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                configured, detail = ClaudeProvider().configured()

            self.assertFalse(configured)
            self.assertIn("installation state is missing", detail)

    def test_unchanged_rate_limits_age_across_renders(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state"
            parsed = {"five_hour": (24.0, 1000.0)}
            with Environment(LLM_HUD_STATE_DIR=str(state)):
                first = claude_module._record_observations(parsed, 500.0)
                later = claude_module._record_observations(parsed, 560.0)
                # A moved value is a new observation no matter which session
                # produced it, so the age restarts.
                moved = claude_module._record_observations(
                    {"five_hour": (25.0, 1000.0)}, 620.0
                )
            self.assertEqual(first["five_hour"], 0.0)
            self.assertEqual(later["five_hour"], 60.0)
            self.assertEqual(moved["five_hour"], 0.0)

    def test_a_reset_time_change_alone_counts_as_a_new_observation(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state"
            with Environment(LLM_HUD_STATE_DIR=str(state)):
                claude_module._record_observations({"5h": (0.0, 1000.0)}, 500.0)
                rolled = claude_module._record_observations(
                    {"5h": (0.0, 2000.0)}, 560.0
                )
            self.assertEqual(rolled["5h"], 0.0)

    def test_unreadable_observations_degrade_to_a_fresh_reading(self):
        for content in ("{broken", json.dumps({"schema": 99, "windows": {}}), "[]"):
            with self.subTest(content=content):
                with tempfile.TemporaryDirectory() as directory:
                    state = Path(directory) / "state"
                    path = state / "observations" / "claude.json"
                    path.parent.mkdir(parents=True)
                    path.write_text(content)
                    with Environment(LLM_HUD_STATE_DIR=str(state)):
                        ages = claude_module._record_observations(
                            {"five_hour": (24.0, None)}, 500.0
                        )
                        self.assertEqual(ages["five_hour"], 0.0)
                        # The unusable file is replaced, so the next tick ages.
                        again = claude_module._record_observations(
                            {"five_hour": (24.0, None)}, 560.0
                        )
                    self.assertEqual(again["five_hour"], 60.0)

    def test_an_observation_from_the_future_reads_as_fresh(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state"
            path = state / "observations" / "claude.json"
            path.parent.mkdir(parents=True)
            path.write_text(
                json.dumps(
                    {
                        "schema": claude_module.OBSERVATION_SCHEMA,
                        "windows": {
                            "five_hour": {
                                "used": 24.0,
                                "resets_at": None,
                                "observed_at": 900.0,
                            }
                        },
                    }
                )
            )
            with Environment(LLM_HUD_STATE_DIR=str(state)):
                ages = claude_module._record_observations(
                    {"five_hour": (24.0, None)}, 500.0
                )
            self.assertEqual(ages["five_hour"], 0.0)

    def test_an_unwritable_observation_cache_still_renders(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / "state"
            state.mkdir()
            # A regular file where the cache directory belongs fails every
            # read and write against it.
            (state / "observations").write_text("not a directory")
            raw = json.dumps(
                {
                    "model": {"display_name": "Opus"},
                    "rate_limits": {"five_hour": {"used_percentage": 24}},
                }
            ).encode()
            with Environment(
                LLM_HUD_STATE_DIR=str(state), LLM_HUD_HOME=str(root), COLUMNS=None
            ):
                self.assertEqual(
                    render(raw, color=False),
                    "Claude · Opus\n5h  ██░░░░░░░░   24% used",
                )

    def test_payloads_without_rate_limits_record_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / "state"
            with Environment(
                LLM_HUD_STATE_DIR=str(state), LLM_HUD_HOME=str(root), COLUMNS=None
            ):
                render(b'{"model":{"display_name":"Opus"}}', color=False)
            self.assertFalse((state / "observations" / "claude.json").exists())

    def test_render_marks_a_window_that_has_stopped_moving(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / "state"
            raw = json.dumps(
                {
                    "model": {"display_name": "Opus"},
                    "rate_limits": {"five_hour": {"used_percentage": 24}},
                }
            ).encode()
            with Environment(
                LLM_HUD_STATE_DIR=str(state), LLM_HUD_HOME=str(root), COLUMNS=None
            ):
                self.assertIn("24% used", render(raw, color=False))
                # Rewind the recorded observation to stand in for an idle
                # stretch in which Claude Code reported the same number.
                path = state / "observations" / "claude.json"
                payload = json.loads(path.read_text())
                payload["windows"]["five_hour"]["observed_at"] -= 8 * 60
                path.write_text(json.dumps(payload))
                aged = render(raw, color=False)
            self.assertIn("·8m", aged)
            self.assertNotIn("used", aged)

    def test_rendering_width_reserves_the_status_line_gutter(self):
        # Claude Code indents the status line past a fixed gutter, so a row
        # sized against the raw COLUMNS is exactly that much too wide.
        with Environment(COLUMNS="80"):
            snapshot = claude_module.snapshot_from_payload({})
        self.assertEqual(snapshot.columns, 80 - claude_module.STATUS_LINE_GUTTER)

    def test_a_terminal_narrower_than_the_gutter_keeps_a_usable_width(self):
        with Environment(COLUMNS="1"):
            snapshot = claude_module.snapshot_from_payload({})
        self.assertEqual(snapshot.columns, 1)

    def test_context_window_renders_as_its_own_bar(self):
        snapshot = claude_module.snapshot_from_payload(
            {"context_window": {"used_percentage": 18.3, "remaining_percentage": 81.7}}
        )
        self.assertEqual(len(snapshot.windows), 1)
        window = snapshot.windows[0]
        self.assertEqual(window.label, "ctx")
        self.assertEqual(window.used, 18.3)
        self.assertEqual(window.remaining, 81.7)
        self.assertIsNone(window.resets_at)
        # The context describes the live session, so it is never aged.
        self.assertIsNone(window.age_seconds)

    def test_context_window_precedes_the_account_windows(self):
        snapshot = claude_module.snapshot_from_payload(
            {
                "rate_limits": {"five_hour": {"used_percentage": 24}},
                "context_window": {"used_percentage": 18},
            }
        )
        self.assertEqual([w.label for w in snapshot.windows], ["ctx", "5h"])

    def test_absent_or_unusable_context_window_adds_no_bar(self):
        for context in (
            None,
            {},
            {"used_percentage": None},
            {"used_percentage": True},
            {"remaining_percentage": True},
            [],
        ):
            with self.subTest(context=context):
                snapshot = claude_module.snapshot_from_payload(
                    {"context_window": context}
                )
                self.assertEqual(snapshot.windows, ())

    def test_effort_level_is_read_when_the_model_reports_one(self):
        self.assertEqual(
            claude_module.snapshot_from_payload({"effort": {"level": "high"}}).effort,
            "high",
        )
        for effort in (None, {}, {"level": ""}, {"level": 3}, "high"):
            with self.subTest(effort=effort):
                self.assertIsNone(
                    claude_module.snapshot_from_payload({"effort": effort}).effort
                )

    def test_render_shows_effort_and_context_alongside_the_quota(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw = json.dumps(
                {
                    "model": {"display_name": "Opus"},
                    "effort": {"level": "high"},
                    "workspace": {"current_dir": str(root / "project")},
                    "context_window": {"used_percentage": 18},
                    "rate_limits": {"five_hour": {"used_percentage": 24}},
                }
            ).encode()
            with Environment(
                LLM_HUD_HOME=str(root),
                LLM_HUD_STATE_DIR=str(root / "state"),
                COLUMNS=None,
            ):
                self.assertEqual(
                    render(raw, color=False),
                    "Claude · Opus high · ~/project\n"
                    "ctx  ████████░░   82% left    5h   ██░░░░░░░░   24% used",
                )

    def test_context_remaining_falls_back_to_the_used_percentage(self):
        snapshot = claude_module.snapshot_from_payload(
            {"context_window": {"used_percentage": 18}}
        )
        self.assertEqual(snapshot.windows[0].remaining, 82)

    def test_context_can_render_from_only_the_remaining_percentage(self):
        snapshot = claude_module.snapshot_from_payload(
            {"context_window": {"remaining_percentage": 82}}
        )
        window = snapshot.windows[0]
        self.assertEqual(window.used, 18)
        self.assertEqual(window.remaining, 82)
        self.assertEqual(
            claude_module.render_footer(
                {"context_window": {"remaining_percentage": 82}}, color=False
            ),
            "Claude\nctx  ████████░░   82% left",
        )

    def test_a_payload_without_a_window_keeps_that_windows_record(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state"
            with Environment(LLM_HUD_STATE_DIR=str(state)):
                claude_module._record_observations(
                    {"five_hour": (24.0, None), "seven_day": (41.0, None)}, 500.0
                )
                # A payload carrying one window says nothing about the other.
                ages = claude_module._record_observations(
                    {"five_hour": (24.0, None)}, 560.0
                )
                self.assertEqual(ages["five_hour"], 60.0)
                # The absent window keeps its history rather than restarting.
                both = claude_module._record_observations(
                    {"five_hour": (24.0, None), "seven_day": (41.0, None)}, 620.0
                )
            self.assertEqual(both["seven_day"], 120.0)

    def test_a_session_before_its_first_response_keeps_the_recorded_windows(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / "state"
            path = state / "observations" / "claude.json"
            with Environment(
                LLM_HUD_STATE_DIR=str(state), LLM_HUD_HOME=str(root), COLUMNS=None
            ):
                render(
                    json.dumps(
                        {
                            "rate_limits": {
                                "five_hour": {"used_percentage": 24},
                                "seven_day": {"used_percentage": 41},
                            }
                        }
                    ).encode(),
                    color=False,
                )
                recorded = json.loads(path.read_text())["windows"]
                # rate_limits is absent until a session's first API response;
                # that must not erase what another session already recorded.
                render(b'{"model":{"display_name":"Opus"}}', color=False)
            self.assertEqual(json.loads(path.read_text())["windows"], recorded)

    def test_an_oversized_observation_cache_is_treated_as_damage(self):
        with tempfile.TemporaryDirectory() as directory:
            state = Path(directory) / "state"
            path = state / "observations" / "claude.json"
            path.parent.mkdir(parents=True)
            padding = "x" * claude_module.MAX_OBSERVATION_BYTES
            path.write_text(
                json.dumps(
                    {
                        "schema": claude_module.OBSERVATION_SCHEMA,
                        "windows": {
                            "five_hour": {
                                "used": 24.0,
                                "resets_at": None,
                                "observed_at": 100.0,
                            }
                        },
                        "padding": padding,
                    }
                )
            )
            with Environment(LLM_HUD_STATE_DIR=str(state)):
                ages = claude_module._record_observations(
                    {"five_hour": (24.0, None)}, 500.0
                )
            self.assertEqual(ages["five_hour"], 0.0)

    def test_the_observation_cache_refuses_to_write_through_a_symlink(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / "state"
            path = state / "observations" / "claude.json"
            path.parent.mkdir(parents=True)
            outside = root / "outside.json"
            outside.write_text("untouched")
            path.symlink_to(outside)
            with Environment(LLM_HUD_STATE_DIR=str(state)):
                # The write is refused, so the render still reports fresh data.
                ages = claude_module._record_observations(
                    {"five_hour": (24.0, None)}, 500.0
                )
            self.assertEqual(ages["five_hour"], 0.0)
            self.assertEqual(outside.read_text(), "untouched")

    @unittest.skipIf(os.name == "nt", "POSIX shell wrapper test")
    def test_no_color_self_command_and_delegation_guard_prevent_recursion(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            state_dir = root / "state"
            user_original = {
                "type": "command",
                "command": "llm-hud render claude --no-color",
                "padding": 2,
                "refreshInterval": 17,
            }
            settings.write_text(json.dumps({"statusLine": user_original}))
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(state_dir),
                COLUMNS=None,
            ):
                provider = ClaudeProvider()
                self.assertEqual(
                    provider.install("/opt/llm-hud").status, "installed"
                )
                saved = json.loads(
                    (state_dir / "providers" / "claude.json").read_text()
                )
                self.assertTrue(saved["original_present"])
                self.assertEqual(saved["original_status_line"], user_original)

                with mock.patch.object(claude_module.subprocess, "Popen") as popen:
                    rendered = render(
                        b'{"model":{"display_name":"Opus"}}', color=False
                    )
                popen.assert_not_called()
                self.assertEqual(rendered, "Claude · Opus")

                self.assertEqual(provider.uninstall().status, "uninstalled")
                self.assertEqual(
                    json.loads(settings.read_text())["statusLine"], user_original
                )

            # Opaque shell wrapper calling back into `llm-hud render claude`:
            # must execute at most once under LLM_HUD_DELEGATING=1.
            calls_log = root / "calls.log"
            wrapper = root / "custom-claude-bar.sh"
            src_dir = Path(__file__).resolve().parents[1] / "src"
            wrapper.write_text(
                "#!/bin/sh\n"
                f"echo tick >> {shlex.quote(str(calls_log))}\n"
                f"PYTHONPATH={shlex.quote(str(src_dir))} "
                f"exec {shlex.quote(sys.executable)} -m llm_hud render claude --no-color\n"
            )
            os.chmod(wrapper, 0o755)
            settings2 = root / "settings2.json"
            state2 = root / "state2"
            settings2.write_text(
                json.dumps(
                    {"statusLine": {"type": "command", "command": str(wrapper)}}
                )
            )
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings2),
                LLM_HUD_STATE_DIR=str(state2),
            ):
                self.assertEqual(
                    ClaudeProvider().install("/opt/llm-hud").status, "installed"
                )
            env = os.environ.copy()
            env["PYTHONPATH"] = str(src_dir)
            env["LLM_HUD_CLAUDE_SETTINGS"] = str(settings2)
            env["LLM_HUD_STATE_DIR"] = str(state2)
            env.pop("LLM_HUD_DELEGATING", None)
            completed = subprocess.run(
                [sys.executable, "-m", "llm_hud", "render", "claude", "--no-color"],
                input=b'{"model":{"display_name":"Opus"}}',
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=10,
                check=False,
            )
            self.assertEqual(
                completed.returncode, 0, completed.stderr.decode("utf-8", "replace")
            )
            self.assertEqual(len(calls_log.read_text().splitlines()), 1)

    def test_render_with_cwd_survives_unresolvable_home(self):
        payload = json.dumps(
            {
                "model": {"display_name": "Opus"},
                "workspace": {"current_dir": "/workspace/project"},
                "rate_limits": {"five_hour": {"used_percentage": 20}},
            }
        ).encode("utf-8")
        with (
            Environment(
                HOME=None,
                USERPROFILE=None,
                LLM_HUD_HOME=None,
                LLM_HUD_STATE_DIR=None,
                LLM_HUD_CLAUDE_SETTINGS=None,
                CLAUDE_CONFIG_DIR=None,
                COLUMNS=None,
            ),
            mock.patch(
                "llm_hud.paths.Path.home", side_effect=RuntimeError("no HOME")
            ),
        ):
            self.assertEqual(
                render(payload, color=False),
                "Claude · Opus · /workspace/project\n"
                "5h  ██░░░░░░░░   20% used",
            )

    def test_journal_protects_backup_across_dir_switch_padding_tweak_and_dup_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings_a = root / "dir-a" / "settings.json"
            settings_b = root / "dir-b" / "settings.json"
            settings_a.parent.mkdir()
            settings_b.parent.mkdir()
            user_orig = {"type": "command", "command": "printf my-claude-bar"}
            settings_a.write_text(json.dumps({"statusLine": user_orig}))
            settings_b.write_text("{}")

            state_root = root / "state"
            journal_path = state_root / "providers" / "claude.journal.json"
            state_path = state_root / "providers" / "claude.json"
            real_unlink = Path.unlink

            def fail_journal_cleanup(self_path: Path, *args, **kwargs) -> None:
                if self_path == journal_path:
                    raise OSError("simulated crash before journal cleanup")
                real_unlink(self_path, *args, **kwargs)

            provider = ClaudeProvider()
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings_a),
                LLM_HUD_STATE_DIR=str(state_root),
            ):
                with mock.patch.object(
                    Path, "unlink", autospec=True, side_effect=fail_journal_cleanup
                ):
                    self.assertEqual(
                        provider.install("/opt/llm-hud").status, "installed"
                    )
                self.assertTrue(journal_path.is_file())

            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings_b),
                LLM_HUD_STATE_DIR=str(state_root),
            ):
                self.assertEqual(provider.uninstall().status, "error")
                self.assertEqual(provider.install("/opt/llm-hud").status, "error")
                self.assertTrue(state_path.is_file())
                self.assertTrue(journal_path.is_file())

            live = json.loads(settings_a.read_text())
            live["statusLine"]["padding"] = 3
            settings_a.write_text(json.dumps(live))
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings_a),
                LLM_HUD_STATE_DIR=str(state_root),
            ):
                self.assertEqual(provider.uninstall().status, "conflict")
                self.assertTrue(state_path.is_file())
                live["statusLine"].pop("padding")
                settings_a.write_text(json.dumps(live))
                self.assertEqual(provider.uninstall().status, "uninstalled")
                self.assertEqual(
                    json.loads(settings_a.read_text())["statusLine"], user_orig
                )

            dup_raw = '{"env": {"A": "1", "A": "2"}}\n'
            settings_b.write_text(dup_raw)
            with Environment(
                LLM_HUD_CLAUDE_SETTINGS=str(settings_b),
                LLM_HUD_STATE_DIR=str(state_root),
            ):
                res = provider.install("/opt/llm-hud")
                self.assertEqual(res.status, "error")
                self.assertIn("duplicate JSON key", res.message)
                self.assertEqual(settings_b.read_text(), dup_raw)


if __name__ == "__main__":
    unittest.main()
