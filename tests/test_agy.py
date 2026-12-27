from __future__ import annotations

import json
import math
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import llm_hud.providers.agy as agy_module
import llm_hud.providers.agy_command as agy_command
from llm_hud.installer import managed_launcher_content
from llm_hud.providers.agy import (
    AgyProvider,
    _is_llm_hud_command,
    _launcher_problem,
    _parse_iso_timestamp,
    render,
    snapshot_from_payload,
)
from tests.support import Environment


DUAL_GROUP_QUOTA = {
    "gemini-5h": {
        "remaining_fraction": 0.76,
        "reset_time": "2099-07-06T06:30:00Z",
    },
    "gemini-weekly": {
        "remaining_fraction": 0.94,
        "reset_time": "2099-07-10T01:00:00Z",
    },
    "3p-5h": {
        "remaining_fraction": 0.59,
        "reset_time": "2099-07-06T08:00:00Z",
    },
    "3p-weekly": {
        "remaining_fraction": 0.68,
        "reset_time": "2099-07-09T01:00:00Z",
    },
}


class AgyProviderTests(unittest.TestCase):
    def test_command_detection_accepts_posix_and_windows_forms(self):
        accepted = (
            "llm-hud render agy",
            "/opt/tools/llm-hud render agy",
            "'/path with spaces/llm-hud' render agy",
            'call "C:\\Program Files\\Python39\\python.exe" -I -B '
            '"C:\\Users\\Jane Doe\\.local\\share\\llm-hud\\bin\\llm-hud" render agy',
            'call "C:\\Program Files\\Python39\\python.exe" -I -B '
            '"C:\\Users\\Jane Doe\\.local\\share\\llm-hud\\bin\\llm-hud-dispatcher" '
            "render agy",
            "call C:\\Users\\alice\\bin\\llm-hud.exe render agy",
        )
        self_variants = (
            "llm-hud render agy --no-color",
            "llm-hud render --no-color agy",
            "'/path with spaces/llm-hud' render agy --no-color",
            "python3 -m llm_hud render agy --no-color",
            "NO_COLOR=1 llm-hud render agy",
            "env NO_COLOR=1 /opt/tools/llm-hud render agy --no-color",
            'call "C:\\Program Files\\Python39\\python.exe" -I -B '
            '"C:\\Users\\Jane Doe\\.local\\share\\llm-hud\\bin\\llm-hud-dispatcher" '
            "render agy --no-color",
            "call C:\\Users\\alice\\bin\\llm-hud.exe render agy --no-color",
        )
        rejected = (
            "not-llm-hud render agy",
            "llm-hud render claude",
            "echo llm-hud render agy",
            "llm-hud render agy --extra",
            "'llm-hud render agy",
            'call "C:\\unterminated render agy',
        )
        for command in accepted:
            with self.subTest(command=command):
                self.assertTrue(_is_llm_hud_command(command))
                self.assertTrue(agy_module._is_any_llm_hud_render_command(command))
        for command in self_variants:
            with self.subTest(self_variant=command):
                # User-authored variants are NOT canonical managed commands
                # (so install preserves them), yet delegation refuses them.
                self.assertFalse(_is_llm_hud_command(command))
                self.assertTrue(agy_module._is_any_llm_hud_render_command(command))
        for command in rejected:
            with self.subTest(command=command):
                self.assertFalse(_is_llm_hud_command(command))

        custom = "'/custom path/hud-launcher' render agy"
        self.assertTrue(_is_llm_hud_command(custom, installed_command=custom))

    def test_windows_cmdline_splitter_round_trips_list2cmdline(self):
        cases = (
            [
                "call",
                r"C:\Program Files\Python39\python.exe",
                "-I",
                "-B",
                r"C:\Users\Jane Doe\.local\share\llm-hud\bin\llm-hud",
                "render",
                "agy",
            ],
            [
                "call",
                r"C:\Trailing Slash Path\\",
                "render",
                "agy",
            ],
        )
        for argv in cases:
            with self.subTest(argv=argv):
                cmdline = f"call {subprocess.list2cmdline(argv[1:])}"
                self.assertEqual(agy_command._split_windows_cmdline(cmdline), argv)

    def test_windows_command_extracts_pinned_python_from_managed_launcher(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            python_exe = root / "Python 3.9" / "python.exe"
            python_exe.parent.mkdir()
            python_exe.write_text("stub")
            os.chmod(python_exe, 0o755)
            dispatcher = root / "install root" / "bin" / "llm-hud"
            dispatcher.parent.mkdir(parents=True)
            dispatcher.write_text("#!/usr/bin/env python3\n")
            launcher = root / "bin" / "llm-hud"
            launcher.parent.mkdir()
            launcher.write_text(
                managed_launcher_content(python_exe.resolve(), dispatcher.resolve())
            )

            with mock.patch.object(agy_command, "_is_windows", return_value=True):
                command = agy_module._status_line_command(str(launcher))
                self.assertTrue(command.startswith("call "))
                self.assertTrue(_is_llm_hud_command(command))
                self.assertIsNone(_launcher_problem(command))

            dispatcher.unlink()
            self.assertIn("launcher does not exist", _launcher_problem(command) or "")

    def test_iso_timestamp_parses_rfc3339_variants_and_rejects_garbage(self):
        self.assertEqual(
            _parse_iso_timestamp("2026-07-06T07:50:32Z"),
            1783324232.0,
        )
        self.assertEqual(
            _parse_iso_timestamp("2026-07-06T15:50:32+08:00"),
            1783324232.0,
        )
        frac = _parse_iso_timestamp("2026-07-06T07:50:32.123456789Z")
        assert frac is not None
        self.assertAlmostEqual(frac, 1783324232.123456, places=5)

        for invalid in (None, 123, "", "not-a-date", "2026-07-06T07:50:32+25:00"):
            with self.subTest(invalid=invalid):
                self.assertIsNone(_parse_iso_timestamp(invalid))

    def test_model_aware_quota_switches_between_gemini_and_claude_gpt_groups(self):
        carbon = snapshot_from_payload(
            {
                "model": {
                    "id": "gemini-4-carbon-high",
                    "display_name": "Gemini 4 Carbon (High)",
                    "effort": "high",
                },
                "context_window": {
                    "context_window_size": 1048576,
                    "remaining_percentage": 86.0,
                },
                "quota": DUAL_GROUP_QUOTA,
            },
            now=1700000000.0,
        )
        self.assertEqual(carbon.provider, "Antigravity")
        self.assertEqual(carbon.model, "Gemini 4 Carbon")
        self.assertEqual(carbon.effort, "high")
        self.assertEqual([w.label for w in carbon.windows], ["ctx", "5h", "7d"])
        self.assertAlmostEqual(carbon.windows[0].remaining or 0.0, 86.0)
        self.assertAlmostEqual(carbon.windows[1].used or 0.0, 24.0)
        self.assertAlmostEqual(carbon.windows[2].used or 0.0, 6.0)

        for model in (
            {
                "id": "claude-opus-5-5-high",
                "display_name": "Claude Opus 5.5 (High)",
                "effort": "high",
            },
            {
                "id": "gpt-5-6-high",
                "display_name": "GPT-5.6 (High)",
                "effort": "high",
            },
        ):
            with self.subTest(model=model["id"]):
                third_party = snapshot_from_payload(
                    {"model": model, "quota": DUAL_GROUP_QUOTA},
                    now=1700000000.0,
                )
                self.assertEqual([w.label for w in third_party.windows], ["5h", "7d"])
                self.assertAlmostEqual(third_party.windows[0].used or 0.0, 41.0)
                self.assertAlmostEqual(third_party.windows[1].used or 0.0, 32.0)

    def test_orchestrator_keeps_non_effort_qualifier_and_extra_maps_to_xhigh(self):
        orchestrator = snapshot_from_payload(
            {
                "model": {
                    "id": "gemini-pro-orchestrator",
                    "display_name": "Orchestrator (Carbon)",
                },
                "quota": DUAL_GROUP_QUOTA,
            },
            now=1700000000.0,
        )
        self.assertEqual(orchestrator.model, "Orchestrator (Carbon)")
        self.assertIsNone(orchestrator.effort)
        self.assertAlmostEqual(orchestrator.windows[0].used or 0.0, 24.0)

        neon_extra = snapshot_from_payload(
            {
                "model": {
                    "id": "gemini-4-neon-xhigh",
                    "display_name": "Gemini 4 Neon (Extra)",
                    "effort": "xhigh",
                },
            }
        )
        self.assertEqual(neon_extra.model, "Gemini 4 Neon")
        self.assertEqual(neon_extra.effort, "xhigh")

    def test_mismatched_disabled_or_unavailable_quota_is_not_misreported(self):
        # Claude selected while payload only carries Gemini buckets: do not
        # attribute Gemini quota to Claude.
        mismatch = snapshot_from_payload(
            {
                "model": {"id": "claude-sonnet-5-5-high", "display_name": "Claude Sonnet 5.5"},
                "quota": {
                    "gemini-weekly": {"remaining_fraction": 0.9},
                },
            }
        )
        self.assertEqual(mismatch.windows, ())

        # Missing remaining_fraction (agy 1.5.28+ unavailable bucket), disabled
        # bucket, non-finite numbers, and unknown context_window_size=0 are skipped.
        unavailable = snapshot_from_payload(
            {
                "model": {"id": "gemini-4-carbon-high"},
                "context_window": {
                    "context_window_size": 0,
                    "used_percentage": 0,
                    "remaining_percentage": 0,
                },
                "quota": {
                    "gemini-5h": {"disabled": True, "remaining_fraction": 0.5},
                    "gemini-weekly": {"reset_time": "2099-07-06T07:50:32Z"},
                },
            }
        )
        self.assertEqual(unavailable.windows, ())

        for bad in (True, False, math.nan, math.inf, -math.inf):
            with self.subTest(bad=bad):
                snap = snapshot_from_payload(
                    {
                        "model": {"id": "gemini-4-carbon-high"},
                        "quota": {"gemini-5h": {"remaining_fraction": bad}},
                    }
                )
                self.assertEqual(snap.windows, ())

    def test_install_sparse_normalization_render_and_uninstall(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            state_dir = root / "state"
            launcher = root / "llm-hud"
            launcher.write_text("#!/bin/sh\nexit 0\n")
            os.chmod(launcher, 0o755)
            with Environment(
                LLM_HUD_HOME=str(root),
                LLM_HUD_AGY_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(state_dir),
                COLUMNS=None,
            ):
                provider = AgyProvider()
                result = provider.install(str(launcher))
                self.assertEqual(result.status, "installed")
                configured_doc = json.loads(settings.read_text())
                self.assertNotIn("refreshInterval", configured_doc["statusLine"])
                self.assertEqual(
                    set(configured_doc["statusLine"]),
                    {"type", "command"},
                )
                self.assertTrue(provider.configured()[0])

                # Simulate Antigravity CLI startup sparse normalization, which
                # drops default statusLine keys such as type="command".
                settings.write_text(
                    json.dumps(
                        {
                            "agentMode": "auto",
                            "statusLine": {
                                "command": configured_doc["statusLine"]["command"],
                            },
                        }
                    )
                )
                self.assertTrue(provider.configured()[0])
                self.assertEqual(provider.install(str(launcher)).status, "installed")

                raw = json.dumps(
                    {
                        "model": {
                            "id": "gemini-4-carbon-high",
                            "display_name": "Gemini 4 Carbon (High)",
                            "effort": "high",
                        },
                        "workspace": {"current_dir": str(root / "project")},
                        "context_window": {
                            "context_window_size": 1048576,
                            "remaining_percentage": 82,
                        },
                        "quota": {
                            "gemini-5h": {"remaining_fraction": 0.76},
                            "3p-5h": {"remaining_fraction": 0.10},
                        },
                        "terminal_width": 120,
                    }
                ).encode("utf-8")
                self.assertEqual(
                    render(raw, color=False),
                    "Antigravity · Gemini 4 Carbon high · ~/project\n"
                    "ctx  ████████░░   82% left    5h   ██░░░░░░░░   24% used",
                )

                self.assertEqual(provider.uninstall().status, "uninstalled")
                after = json.loads(settings.read_text())
                self.assertNotIn("statusLine", after)
                self.assertEqual(after["agentMode"], "auto")

    def test_existing_status_line_is_delegated_and_restored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            original = {
                "command": "printf existing-agy",
                "padding": 2,
                "stack_with_default": True,
            }
            settings.write_text(
                json.dumps({"colorScheme": "tokyo night", "statusLine": original})
            )
            with Environment(
                LLM_HUD_HOME=str(root),
                LLM_HUD_AGY_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
                COLUMNS=None,
            ):
                provider = AgyProvider()
                self.assertEqual(provider.install("/opt/llm-hud").status, "installed")
                installed_sl = json.loads(settings.read_text())["statusLine"]
                self.assertEqual(installed_sl["padding"], 2)
                self.assertNotIn("stack_with_default", installed_sl)

                output = render(
                    b'{"model":{"display_name":"Gemini 4 Carbon"}}',
                    color=False,
                )
                self.assertEqual(
                    output,
                    "existing-agy\nAntigravity · Gemini 4 Carbon",
                )

                self.assertEqual(provider.uninstall().status, "uninstalled")
                restored_doc = json.loads(settings.read_text())
                self.assertEqual(restored_doc["statusLine"], original)
                self.assertEqual(restored_doc["colorScheme"], "tokyo night")

    def test_disabled_original_status_line_is_not_executed_but_is_restored(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            original = {"command": "printf should-not-run", "enabled": False}
            settings.write_text(json.dumps({"statusLine": original}))
            with Environment(
                LLM_HUD_HOME=str(root),
                LLM_HUD_AGY_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = AgyProvider()
                self.assertEqual(provider.install("/opt/llm-hud").status, "installed")
                output = render(
                    b'{"model":{"display_name":"Gemini 4 Carbon"}}',
                    color=False,
                )
                self.assertEqual(output, "Antigravity · Gemini 4 Carbon")
                self.assertEqual(provider.uninstall().status, "uninstalled")
                self.assertEqual(
                    json.loads(settings.read_text())["statusLine"], original
                )

    def test_user_disabling_or_customizing_status_line_after_install_conflicts(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            with Environment(
                LLM_HUD_AGY_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = AgyProvider()
                self.assertEqual(provider.install("/opt/llm-hud").status, "installed")
                doc = json.loads(settings.read_text())
                doc["statusLine"]["enabled"] = False
                settings.write_text(json.dumps(doc))

                configured, detail = provider.configured()
                self.assertFalse(configured)
                self.assertIn("changed after installation", detail)
                self.assertEqual(provider.install("/opt/llm-hud").status, "conflict")
                self.assertEqual(provider.uninstall().status, "conflict")
                self.assertEqual(provider.forget().status, "forgotten")

                # Reinstalling after --forget when our renderer command is left
                # behind must not record llm-hud itself as the original command.
                doc["statusLine"].pop("enabled", None)
                settings.write_text(json.dumps(doc))
                self.assertEqual(provider.install("/opt/llm-hud").status, "installed")
                self.assertEqual(provider.uninstall().status, "uninstalled")
                self.assertNotIn("statusLine", json.loads(settings.read_text()))

    def test_interrupted_journal_recovers_and_expired_window_shows_pending(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            state_dir = root / "state" / "providers"
            state_dir.mkdir(parents=True)
            pending = {
                "schema": 1,
                "settings_path": str(settings.resolve(strict=False)),
                "original_present": False,
                "original_status_line": None,
                "installed_command": "/opt/llm-hud render agy",
                "installed_status_line": {
                    "type": "command",
                    "command": "/opt/llm-hud render agy",
                },
            }
            (state_dir / "agy.journal.json").write_text(
                json.dumps(
                    {
                        "schema": 1,
                        "op": "install",
                        "previous_state": None,
                        "pending_state": pending,
                    }
                )
            )
            # Antigravity normalized the written config before crash recovery ran.
            settings.write_text(
                json.dumps({"statusLine": {"command": "/opt/llm-hud render agy"}})
            )
            with Environment(
                LLM_HUD_AGY_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(root / "state"),
                COLUMNS=None,
            ):
                provider = AgyProvider()
                self.assertFalse(provider.configured()[0])
                self.assertEqual(provider.uninstall().status, "uninstalled")
                self.assertFalse((state_dir / "agy.journal.json").exists())
                self.assertFalse((state_dir / "agy.json").exists())
                self.assertNotIn("statusLine", json.loads(settings.read_text()))

                expired_payload = json.dumps(
                    {
                        "model": {"id": "claude-opus-5-5-high", "display_name": "Claude Opus 5.5"},
                        "quota": {
                            "3p-5h": {
                                "remaining_fraction": 0.4,
                                "reset_time": "2000-01-01T00:00:00Z",
                            },
                            "3p-weekly": {
                                "remaining_fraction": 0.75,
                                "reset_in_seconds": 3600,
                            },
                        },
                    }
                ).encode("utf-8")
                rendered = render(expired_payload, color=False)
                self.assertIn("5h  ░░░░░░░░░░    --  ↻ pending", rendered)
                self.assertIn("25% used", rendered)

    def test_windows_pathext_works_on_pre_312_which_without_mocks(self):
        # CPython < 3.12 skips PATHEXT inside shutil.which() whenever the
        # candidate path contains a directory separator. Enforce that exact
        # pre-3.12 behavior against real files on disk (no mock answers).
        def pre_312_which(cmd: str, *args, **kwargs):
            del args, kwargs
            if "/" in cmd or "\\" in cmd:
                return cmd if os.path.isfile(cmd) else None
            return None

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            python_dir = root / "Python39"
            python_dir.mkdir()
            python_exe = python_dir / "python.exe"
            python_exe.write_text("stub")
            extensionless_python = python_dir / "python"
            self.assertFalse(extensionless_python.exists())

            dispatcher = root / "runtime" / "bin" / "llm-hud-dispatcher"
            dispatcher.parent.mkdir(parents=True)
            dispatcher.write_text("#!/usr/bin/env python3\n")

            launcher = root / "bin" / "llm-hud"
            launcher.parent.mkdir(parents=True)
            launcher.write_text(
                managed_launcher_content(str(extensionless_python), dispatcher)
            )
            settings = root / "settings.json"
            state_dir = root / "state"

            with (
                Environment(
                    LLM_HUD_AGY_SETTINGS=str(settings),
                    LLM_HUD_STATE_DIR=str(state_dir),
                    PATHEXT=".COM;.EXE;.BAT;.CMD",
                ),
                mock.patch.object(agy_command, "_is_windows", return_value=True),
                mock.patch(
                    "llm_hud.providers.agy_command.shutil.which", side_effect=pre_312_which
                ),
            ):
                self.assertEqual(
                    agy_command._normalize_windows_path("/c/Users/alice/llm-hud"),
                    r"C:\Users\alice\llm-hud",
                )
                # 1. Installing resolves extensionless python -> python.exe.
                provider = AgyProvider()
                self.assertEqual(provider.install(str(launcher)).status, "installed")
                configured_cmd = json.loads(settings.read_text())["statusLine"]["command"]
                self.assertIn(str(python_exe), configured_cmd)
                ok, detail = provider.configured()
                self.assertTrue(ok, detail)

                # 2. Even an existing config written without `.exe` validates cleanly.
                raw_cmd = (
                    f'call "{extensionless_python}" -I -B "{dispatcher}" render agy'
                )
                self.assertIsNone(_launcher_problem(raw_cmd))

                # 3. Removing python.exe is caught accurately as missing interpreter.
                python_exe.unlink()
                problem = _launcher_problem(raw_cmd)
                self.assertIsNotNone(problem)
                self.assertIn("Python interpreter does not exist", problem or "")

    def test_preexisting_no_color_self_command_is_restored_without_delegation(self):
        user_original = {
            "type": "command",
            "command": "llm-hud render agy --no-color",
            "padding": 2,
        }
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            state_dir = root / "state"
            settings.write_text(json.dumps({"statusLine": user_original}))
            with Environment(
                LLM_HUD_AGY_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(state_dir),
                COLUMNS=None,
            ):
                provider = AgyProvider()
                self.assertEqual(provider.install("/opt/llm-hud").status, "installed")
                saved_state = json.loads(
                    (state_dir / "providers" / "agy.json").read_text()
                )
                self.assertTrue(saved_state["original_present"])
                self.assertEqual(saved_state["original_status_line"], user_original)

                with mock.patch.object(subprocess, "Popen") as popen:
                    out = render(
                        b'{"model":{"display_name":"Gemini 4 Carbon"}}', color=False
                    )
                popen.assert_not_called()
                self.assertEqual(out, "Antigravity · Gemini 4 Carbon")

                self.assertEqual(provider.uninstall().status, "uninstalled")
                self.assertEqual(
                    json.loads(settings.read_text())["statusLine"], user_original
                )

    @unittest.skipIf(os.name == "nt", "POSIX shell wrapper test")
    def test_delegation_recursion_guard_caps_opaque_wrapper_to_depth_one(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings = root / "settings.json"
            state_dir = root / "state"
            calls_log = root / "calls.log"
            wrapper = root / "custom-user-bar.sh"
            src_dir = Path(__file__).resolve().parents[1] / "src"
            wrapper.write_text(
                "#!/bin/sh\n"
                f"echo tick >> {shlex.quote(str(calls_log))}\n"
                f"PYTHONPATH={shlex.quote(str(src_dir))} "
                f"exec {shlex.quote(sys.executable)} -m llm_hud render agy --no-color\n"
            )
            os.chmod(wrapper, 0o755)
            settings.write_text(
                json.dumps(
                    {
                        "statusLine": {
                            "type": "command",
                            "command": str(wrapper),
                        }
                    }
                )
            )
            with Environment(
                LLM_HUD_AGY_SETTINGS=str(settings),
                LLM_HUD_STATE_DIR=str(state_dir),
            ):
                self.assertEqual(
                    AgyProvider().install("/opt/llm-hud").status, "installed"
                )

            env = os.environ.copy()
            env["PYTHONPATH"] = str(src_dir)
            env["LLM_HUD_AGY_SETTINGS"] = str(settings)
            env["LLM_HUD_STATE_DIR"] = str(state_dir)
            env.pop("LLM_HUD_DELEGATING", None)
            completed = subprocess.run(
                [sys.executable, "-m", "llm_hud", "render", "agy", "--no-color"],
                input=b'{"model":{"display_name":"Gemini 4 Carbon"}}',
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

    def test_model_quota_hides_unowned_subfamily_and_ambiguous_buckets(self):
        # Exact regression: Carbon must NEVER display a Flash-only bucket.
        carbon_with_flash_only = json.dumps(
            {
                "model": {"id": "gemini-4-carbon-high"},
                "quota": {
                    "gemini-flash-5h": {"remaining_fraction": 0.19},
                },
            }
        ).encode("utf-8")
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with Environment(
                LLM_HUD_STATE_DIR=str(root / "state"),
                LLM_HUD_AGY_SETTINGS=str(root / "settings.json"),
                COLUMNS=None,
            ):
                self.assertEqual(
                    render(carbon_with_flash_only, color=False),
                    "Antigravity · gemini-4-carbon-high",
                )

        # Orchestrator with only a Flash bucket must also hide quota.
        orch_snap = snapshot_from_payload(
            {
                "model": {"id": "orchestrator", "display_name": "Orchestrator"},
                "quota": {"gemini-flash-5h": {"remaining_fraction": 0.19}},
            }
        )
        self.assertEqual(orch_snap.windows, ())

        # Unknown model with a Gemini bucket must not borrow Gemini's quota.
        unknown_snap = snapshot_from_payload(
            {
                "model": {"id": "deepseek-r1"},
                "quota": {"gemini-5h": {"remaining_fraction": 0.40}},
            }
        )
        self.assertEqual(unknown_snap.windows, ())

        # Gemini 3.8 Flash picks gemini-flash-5h over generic gemini-5h, while
        # Carbon alongside both picks generic gemini-5h.
        mixed_quota = {
            "gemini-5h": {"remaining_fraction": 0.76},
            "gemini-flash-5h": {"remaining_fraction": 0.90},
            "3p-5h": {"remaining_fraction": 0.50},
        }
        flash_snap = snapshot_from_payload(
            {
                "model": {
                    "id": "gemini-3.8-flash",
                    "display_name": "Gemini 3.8 Flash",
                },
                "quota": mixed_quota,
            }
        )
        self.assertAlmostEqual(flash_snap.windows[0].used or 0.0, 10.0)

        carbon_snap = snapshot_from_payload(
            {
                "model": {"id": "gemini-4-carbon-high"},
                "quota": mixed_quota,
            }
        )
        self.assertAlmostEqual(carbon_snap.windows[0].used or 0.0, 24.0)

        o3_snap = snapshot_from_payload(
            {
                "model": {"id": "o3-high", "display_name": "o3 (High)", "effort": "high"},
                "quota": DUAL_GROUP_QUOTA,
            },
            now=1700000000.0,
        )
        self.assertAlmostEqual(o3_snap.windows[0].used or 0.0, 41.0)

        # Sub-family 5h bucket paired with a shared parent-group weekly bucket
        # must display both windows instead of dropping the weekly limit.
        hybrid_flash = snapshot_from_payload(
            {
                "model": {
                    "id": "gemini-3.8-flash",
                    "display_name": "Gemini 3.8 Flash",
                },
                "quota": {
                    "gemini-flash-5h": {"remaining_fraction": 0.90},
                    "gemini-weekly": {"remaining_fraction": 0.80},
                },
            }
        )
        self.assertEqual([w.label for w in hybrid_flash.windows], ["5h", "7d"])
        self.assertAlmostEqual(hybrid_flash.windows[0].used or 0.0, 10.0)
        self.assertAlmostEqual(hybrid_flash.windows[1].used or 0.0, 20.0)

        # An explicitly disabled sub-family weekly bucket is NOT overridden by
        # the parent group's weekly bucket.
        disabled_sub_weekly = snapshot_from_payload(
            {
                "model": {"id": "gemini-3.8-flash"},
                "quota": {
                    "gemini-flash-5h": {"remaining_fraction": 0.90},
                    "gemini-flash-weekly": {
                        "remaining_fraction": 0.50,
                        "disabled": True,
                    },
                    "gemini-weekly": {"remaining_fraction": 0.80},
                },
            }
        )
        self.assertEqual([w.label for w in disabled_sub_weekly.windows], ["5h"])

    def test_journal_protects_backup_across_dir_switch_padding_tweak_and_dup_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            settings_a = root / "dir-a" / "settings.json"
            settings_b = root / "dir-b" / "settings.json"
            settings_a.parent.mkdir()
            settings_b.parent.mkdir()
            user_orig = {"type": "command", "command": "printf my-agy-bar"}
            settings_a.write_text(json.dumps({"statusLine": user_orig}))
            settings_b.write_text("{}")

            state_root = root / "state"
            journal_path = state_root / "providers" / "agy.journal.json"
            state_path = state_root / "providers" / "agy.json"
            real_unlink = Path.unlink

            def fail_journal_cleanup(self_path: Path, *args, **kwargs) -> None:
                if self_path == journal_path:
                    raise OSError("simulated crash before journal cleanup")
                real_unlink(self_path, *args, **kwargs)

            provider = AgyProvider()
            with Environment(
                LLM_HUD_AGY_SETTINGS=str(settings_a),
                LLM_HUD_STATE_DIR=str(state_root),
            ):
                with mock.patch.object(
                    Path, "unlink", autospec=True, side_effect=fail_journal_cleanup
                ):
                    self.assertEqual(
                        provider.install("/opt/llm-hud").status, "installed"
                    )
                self.assertTrue(journal_path.is_file())

            # 1. Switching config path must fail closed without deleting state/journal.
            with Environment(
                LLM_HUD_AGY_SETTINGS=str(settings_b),
                LLM_HUD_STATE_DIR=str(state_root),
            ):
                self.assertEqual(provider.uninstall().status, "error")
                self.assertEqual(provider.install("/opt/llm-hud").status, "error")
                self.assertTrue(state_path.is_file())
                self.assertTrue(journal_path.is_file())

            # 2. Back on settings_a, user adjusts padding before journal recovery:
            # uninstall must conflict while keeping user_orig intact.
            live = json.loads(settings_a.read_text())
            live["statusLine"]["padding"] = 4
            settings_a.write_text(json.dumps(live))
            with Environment(
                LLM_HUD_AGY_SETTINGS=str(settings_a),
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

            # 3. Duplicate JSON keys fail closed without touching bytes on disk.
            dup_raw = '{"theme": "a", "theme": "b"}\n'
            settings_b.write_text(dup_raw)
            with Environment(
                LLM_HUD_AGY_SETTINGS=str(settings_b),
                LLM_HUD_STATE_DIR=str(state_root),
            ):
                res = provider.install("/opt/llm-hud")
                self.assertEqual(res.status, "error")
                self.assertIn("duplicate JSON key", res.message)
                self.assertEqual(settings_b.read_text(), dup_raw)

    def test_render_and_provider_ops_survive_missing_home_with_cwd(self):
        payload = json.dumps(
            {
                "model": {"display_name": "Gemini 4 Carbon"},
                "cwd": "/workspace/llm-hud",
                "workspace": {"current_dir": "/workspace/llm-hud"},
                "quota": {"gemini-5h": {"remaining_fraction": 0.75}},
            }
        ).encode("utf-8")
        with (
            Environment(
                HOME=None,
                USERPROFILE=None,
                LLM_HUD_HOME=None,
                LLM_HUD_STATE_DIR=None,
                LLM_HUD_AGY_SETTINGS=None,
                COLUMNS=None,
            ),
            mock.patch(
                "llm_hud.paths.Path.home", side_effect=RuntimeError("no HOME")
            ),
        ):
            self.assertEqual(
                render(payload, color=False),
                "Antigravity · Gemini 4 Carbon · /workspace/llm-hud\n"
                "5h  ███░░░░░░░   25% used",
            )
            provider = AgyProvider()
            configured, detail = provider.configured()
            self.assertFalse(configured)
            self.assertIn("no HOME", detail)
            self.assertEqual(provider.install("/opt/llm-hud").status, "error")
            self.assertEqual(provider.uninstall().status, "error")
            self.assertEqual(provider.forget().status, "error")


if __name__ == "__main__":
    unittest.main()
