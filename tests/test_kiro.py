from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from llm_hud.providers.kiro import KiroProvider, MANAGED_SEGMENTS
from llm_hud.storage import ContentChangedError
from tests.support import Environment


class KiroProviderTests(unittest.TestCase):
    def test_probes_kiro_cli_binary_not_kiro_ide(self):
        provider = KiroProvider()
        self.assertEqual(provider.id, "kiro")
        self.assertEqual(provider.command, "kiro-cli")
        self.assertEqual(provider.capabilities.integration, "native")
        self.assertEqual(
            provider.capabilities.persistent_metrics,
            ("model", "cwd", "context", "quota", "credits"),
        )
        with (
            Environment(LLM_HUD_KIRO_BIN=None),
            mock.patch("shutil.which", return_value="/opt/bin/kiro-cli") as which,
        ):
            self.assertEqual(provider.executable(), "/opt/bin/kiro-cli")
            which.assert_called_once_with("kiro-cli")

    def test_installs_and_restores_absent_status_line_keys(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "settings" / "cli.json"
            config.parent.mkdir(parents=True)
            config.write_text(json.dumps({"chat.defaultModel": "claude-sonnet-4.6"}))
            with Environment(
                LLM_HUD_KIRO_CONFIG=str(config),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = KiroProvider()
                self.assertFalse(provider.configured()[0])
                self.assertEqual(provider.install("ignored").status, "installed")
                configured, detail = provider.configured()
                self.assertTrue(configured, detail)
                self.assertIn("workspace .kiro/settings/cli.json", detail)

                written = json.loads(config.read_text())
                expected = {segment: True for segment in MANAGED_SEGMENTS}
                self.assertEqual(written["chat.statusLine.tui"], expected)
                self.assertEqual(written["chat.statusLine.lite"], expected)
                self.assertEqual(written["chat.defaultModel"], "claude-sonnet-4.6")

                # Reinstall is idempotent.
                self.assertEqual(provider.install("ignored").status, "installed")
                self.assertEqual(provider.uninstall().status, "uninstalled")
                restored = json.loads(config.read_text())
                self.assertEqual(restored, {"chat.defaultModel": "claude-sonnet-4.6"})
                self.assertEqual(provider.uninstall().status, "skipped")

    def test_preserves_preexisting_and_post_install_unmanaged_segments(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "cli.json"
            config.write_text(
                json.dumps(
                    {
                        "chat.statusLine.tui": {"date": True, "credits": False},
                    }
                )
            )
            with Environment(
                LLM_HUD_KIRO_CONFIG=str(config),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = KiroProvider()
                self.assertEqual(provider.install("ignored").status, "installed")
                written = json.loads(config.read_text())
                self.assertEqual(
                    written["chat.statusLine.tui"],
                    {
                        "date": True,
                        "usage": True,
                        "credits": True,
                        "sessionCredits": True,
                    },
                )

                # User toggles an unmanaged segment ("time": True) in /settings display.
                written["chat.statusLine.tui"]["time"] = True
                written["chat.statusLine.lite"]["time"] = True
                config.write_text(json.dumps(written))

                self.assertTrue(provider.configured()[0])
                self.assertEqual(provider.uninstall().status, "uninstalled")
                restored = json.loads(config.read_text())
                self.assertEqual(
                    restored["chat.statusLine.tui"],
                    {"date": True, "credits": False, "time": True},
                )
                self.assertEqual(
                    restored["chat.statusLine.lite"],
                    {"time": True},
                )

    def test_reinstall_after_unmanaged_addition_keeps_true_preinstall_original(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "cli.json"
            config.write_text("{}\n")
            state_file = root / "state" / "providers" / "kiro.json"
            with Environment(
                LLM_HUD_KIRO_CONFIG=str(config),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = KiroProvider()
                self.assertEqual(provider.install("ignored").status, "installed")

                # User toggles an unmanaged segment, then upgrades/reinstalls llm-hud.
                doc = json.loads(config.read_text())
                doc["chat.statusLine.tui"]["time"] = True
                config.write_text(json.dumps(doc))
                self.assertEqual(provider.install("ignored").status, "installed")
                self.assertTrue(
                    json.loads(config.read_text())["chat.statusLine.tui"]["time"]
                )

                # Saved original_present=False must remain consistent (empty original),
                # so manually reverting cli.json to {} still uninstalls cleanly.
                config.write_text("{}\n")
                self.assertEqual(provider.uninstall().status, "uninstalled")
                self.assertFalse(state_file.exists())

    def test_managed_segment_customization_causes_conflict_until_forgotten(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "cli.json"
            with Environment(
                LLM_HUD_KIRO_CONFIG=str(config),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = KiroProvider()
                self.assertEqual(provider.install("ignored").status, "installed")
                written = json.loads(config.read_text())
                written["chat.statusLine.tui"]["credits"] = False
                config.write_text(json.dumps(written))

                configured, detail = provider.configured()
                self.assertFalse(configured)
                self.assertIn("changed after installation", detail)
                self.assertEqual(provider.install("ignored").status, "conflict")
                self.assertEqual(provider.uninstall().status, "conflict")
                self.assertEqual(provider.forget().status, "forgotten")
                self.assertFalse(
                    json.loads(config.read_text())["chat.statusLine.tui"]["credits"]
                )

    def test_manual_revert_to_original_is_recognized_on_uninstall(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "cli.json"
            config.write_text("{}\n")
            state_file = root / "state" / "providers" / "kiro.json"
            with Environment(
                LLM_HUD_KIRO_CONFIG=str(config),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = KiroProvider()
                self.assertEqual(provider.install("ignored").status, "installed")
                self.assertTrue(state_file.is_file())
                config.write_text("{}\n")

                result = provider.uninstall()
                self.assertEqual(result.status, "uninstalled")
                self.assertFalse(state_file.exists())

    def test_rejects_bom_and_invalid_segment_shapes_without_clobbering(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "cli.json"
            with Environment(
                LLM_HUD_KIRO_CONFIG=str(config),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = KiroProvider()

                config.write_bytes(b"\xef\xbb\xbf{}\n")
                res = provider.install("ignored")
                self.assertEqual(res.status, "error")
                self.assertIn("byte order mark", res.message)

                bad_raw = '{"chat.statusLine.tui": {"usage": "yes"}}\n'
                config.write_text(bad_raw)
                res = provider.install("ignored")
                self.assertEqual(res.status, "error")
                self.assertIn("boolean flags", res.message)
                self.assertEqual(config.read_text(), bad_raw)

    def test_concurrent_external_change_rolls_back_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "cli.json"
            config.write_text("{}\n")
            state_file = root / "state" / "providers" / "kiro.json"
            with (
                Environment(
                    LLM_HUD_KIRO_CONFIG=str(config),
                    LLM_HUD_STATE_DIR=str(root / "state"),
                ),
                mock.patch(
                    "llm_hud.providers.kiro.atomic_write_json",
                    side_effect=ContentChangedError("changed concurrently"),
                ),
            ):
                result = KiroProvider().install("ignored")
                self.assertEqual(result.status, "conflict")
                self.assertFalse(state_file.exists())

    def test_interrupted_install_journal_commits_when_config_already_landed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "cli.json"
            expected = {segment: True for segment in MANAGED_SEGMENTS}
            config.write_text(
                json.dumps(
                    {
                        "chat.statusLine.tui": expected,
                        "chat.statusLine.lite": expected,
                    }
                )
            )
            state_dir = root / "state" / "providers"
            state_dir.mkdir(parents=True)
            pending = {
                "schema": 1,
                "config_path": str(config.resolve(strict=False)),
                "surfaces": {
                    surface: {
                        "original_present": False,
                        "original_segments": {},
                        "installed_segments": expected,
                    }
                    for surface in ("tui", "lite")
                },
            }
            (state_dir / "kiro.journal.json").write_text(
                json.dumps(
                    {
                        "schema": 1,
                        "op": "install",
                        "previous_state": None,
                        "pending_state": pending,
                    }
                )
            )
            with Environment(
                LLM_HUD_KIRO_CONFIG=str(config),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = KiroProvider()
                self.assertFalse(provider.configured()[0])
                self.assertEqual(provider.uninstall().status, "uninstalled")
                self.assertEqual(json.loads(config.read_text()), {})
                self.assertFalse((state_dir / "kiro.journal.json").exists())
                self.assertFalse((state_dir / "kiro.json").exists())

    def test_interrupted_install_plus_unmanaged_user_edit_restores_original(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "cli.json"
            state_dir = root / "state" / "providers"
            config.write_text(
                json.dumps(
                    {
                        "chat.statusLine.tui": {"credits": False},
                        "chat.statusLine.lite": {"credits": False},
                    }
                )
            )
            journal_path = state_dir / "kiro.journal.json"
            real_unlink = Path.unlink

            def fail_journal_cleanup(self_path: Path, *args, **kwargs) -> None:
                if self_path == journal_path:
                    raise OSError("simulated crash before journal cleanup")
                real_unlink(self_path, *args, **kwargs)

            with Environment(
                LLM_HUD_KIRO_CONFIG=str(config),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = KiroProvider()
                with mock.patch.object(
                    Path, "unlink", autospec=True, side_effect=fail_journal_cleanup
                ):
                    self.assertEqual(provider.install("ignored").status, "installed")
                self.assertTrue(journal_path.is_file())

                # User toggles an unmanaged setting (`time: true`) in Kiro CLI.
                live = json.loads(config.read_text())
                live["chat.statusLine.tui"]["time"] = True
                config.write_text(json.dumps(live))

                uninstalled = provider.uninstall()
                self.assertEqual(uninstalled.status, "uninstalled", uninstalled.message)
                restored = json.loads(config.read_text())
                self.assertEqual(
                    restored,
                    {
                        "chat.statusLine.tui": {"credits": False, "time": True},
                        "chat.statusLine.lite": {"credits": False},
                    },
                )
                self.assertFalse(journal_path.exists())
                self.assertFalse((state_dir / "kiro.json").exists())

    def test_interrupted_install_plus_managed_user_edit_conflicts_without_losing_state(
        self,
    ):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "cli.json"
            state_dir = root / "state" / "providers"
            config.write_text(
                json.dumps(
                    {
                        "chat.statusLine.tui": {"credits": False},
                        "chat.statusLine.lite": {"credits": False},
                    }
                )
            )
            journal_path = state_dir / "kiro.journal.json"
            real_unlink = Path.unlink

            def fail_journal_cleanup(self_path: Path, *args, **kwargs) -> None:
                if self_path == journal_path:
                    raise OSError("simulated crash before journal cleanup")
                real_unlink(self_path, *args, **kwargs)

            with Environment(
                LLM_HUD_KIRO_CONFIG=str(config),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                provider = KiroProvider()
                with mock.patch.object(
                    Path, "unlink", autospec=True, side_effect=fail_journal_cleanup
                ):
                    self.assertEqual(provider.install("ignored").status, "installed")
                self.assertTrue(journal_path.is_file())

                # User modifies one managed segment while `credits: true` from
                # install is still active: uninstall must conflict, NOT discard
                # `credits: false` by pretending install never happened.
                live = json.loads(config.read_text())
                live["chat.statusLine.tui"]["usage"] = False
                config.write_text(json.dumps(live))

                conflict = provider.uninstall()
                self.assertEqual(conflict.status, "conflict")
                self.assertTrue((state_dir / "kiro.json").is_file())

                # Re-enabling `usage: true` allows clean uninstall back to `credits: false`.
                live["chat.statusLine.tui"]["usage"] = True
                config.write_text(json.dumps(live))
                self.assertEqual(provider.uninstall().status, "uninstalled")
                self.assertEqual(
                    json.loads(config.read_text()),
                    {
                        "chat.statusLine.tui": {"credits": False},
                        "chat.statusLine.lite": {"credits": False},
                    },
                )

    def test_corrupt_journal_or_dir_switch_or_dup_keys_fails_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "cli.json"
            config.write_text("{}")
            state_dir = root / "state" / "providers"
            state_dir.mkdir(parents=True)
            (state_dir / "kiro.journal.json").write_text(
                json.dumps(
                    {
                        "schema": 1,
                        "op": "install",
                        "previous_state": None,
                        "pending_state": {
                            "schema": 1,
                            "config_path": str(config.resolve(strict=False)),
                            "surfaces": "corrupt",
                        },
                    }
                )
            )
            with Environment(
                LLM_HUD_KIRO_CONFIG=str(config),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                result = KiroProvider().uninstall()
                self.assertEqual(result.status, "error")
                self.assertTrue((state_dir / "kiro.journal.json").is_file())
                self.assertEqual(KiroProvider().forget().status, "forgotten")

            # Interrupted install on config_a must not be wiped when run against config_b.
            config_a = root / "a" / "cli.json"
            config_b = root / "b" / "cli.json"
            config_a.parent.mkdir()
            config_b.parent.mkdir()
            orig_a = {
                "chat.statusLine.tui": {"credits": False},
                "chat.statusLine.lite": {"credits": False},
            }
            config_a.write_text(json.dumps(orig_a))
            config_b.write_text("{}")
            journal_path = state_dir / "kiro.journal.json"
            real_unlink = Path.unlink

            def fail_journal_cleanup(self_path: Path, *args, **kwargs) -> None:
                if self_path == journal_path:
                    raise OSError("simulated crash before journal cleanup")
                real_unlink(self_path, *args, **kwargs)

            provider = KiroProvider()
            with Environment(
                LLM_HUD_KIRO_CONFIG=str(config_a),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                with mock.patch.object(
                    Path, "unlink", autospec=True, side_effect=fail_journal_cleanup
                ):
                    self.assertEqual(provider.install("ignored").status, "installed")

            with Environment(
                LLM_HUD_KIRO_CONFIG=str(config_b),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                self.assertEqual(provider.uninstall().status, "error")
                self.assertTrue((state_dir / "kiro.json").is_file())
                self.assertTrue(journal_path.is_file())

            with Environment(
                LLM_HUD_KIRO_CONFIG=str(config_a),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                self.assertEqual(provider.uninstall().status, "uninstalled")
                self.assertEqual(json.loads(config_a.read_text()), orig_a)

            dup_raw = '{"chat.defaultModel": "a", "chat.defaultModel": "b"}\n'
            config_b.write_text(dup_raw)
            with Environment(
                LLM_HUD_KIRO_CONFIG=str(config_b),
                LLM_HUD_STATE_DIR=str(root / "state"),
            ):
                dup_res = provider.install("ignored")
                self.assertEqual(dup_res.status, "error")
                self.assertIn("duplicate JSON key", dup_res.message)
                self.assertEqual(config_b.read_text(), dup_raw)


if __name__ == "__main__":
    unittest.main()
