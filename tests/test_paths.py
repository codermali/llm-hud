from __future__ import annotations

import unittest
from pathlib import Path
from unittest import mock

from llm_hud.paths import agy_settings_path, home_dir, kiro_config_path
from tests.support import Environment


class HomePathTests(unittest.TestCase):
    def test_explicit_home_does_not_query_the_system_home(self):
        with (
            Environment(LLM_HUD_HOME="/explicit/home"),
            mock.patch("llm_hud.paths.Path.home", side_effect=RuntimeError("no home")),
        ):
            self.assertEqual(home_dir(), Path("/explicit/home"))

    def test_empty_home_override_uses_the_system_home(self):
        expected = Path("/system/home")
        with (
            Environment(LLM_HUD_HOME=""),
            mock.patch("llm_hud.paths.Path.home", return_value=expected),
        ):
            self.assertEqual(home_dir(), expected)

    def test_agy_settings_path_follows_home_and_explicit_override(self):
        home = Path("/explicit/home").resolve(strict=False)
        with Environment(LLM_HUD_HOME=str(home), LLM_HUD_AGY_SETTINGS=None):
            self.assertEqual(
                agy_settings_path(),
                home / ".gemini" / "antigravity-cli" / "settings.json",
            )
        override = home / "custom-agy.json"
        with Environment(LLM_HUD_HOME=str(home), LLM_HUD_AGY_SETTINGS=str(override)):
            self.assertEqual(agy_settings_path(), override)

    def test_kiro_config_path_enforces_kiro_home_boundaries(self):
        base = Path("/explicit").resolve(strict=False)
        home = base / "users" / "alice"
        profile = base / "profiles" / "work-kiro"
        default_config = home / ".kiro" / "settings" / "cli.json"

        with Environment(
            LLM_HUD_HOME=str(home),
            LLM_HUD_KIRO_CONFIG=None,
            KIRO_HOME=str(profile),
        ):
            self.assertEqual(kiro_config_path(), profile / "settings" / "cli.json")

        for rejected in (
            "relative/kiro",
            str(Path(home.anchor)),
            str(base),
            str(home),
        ):
            with self.subTest(kiro_home=rejected), Environment(
                LLM_HUD_HOME=str(home),
                LLM_HUD_KIRO_CONFIG=None,
                KIRO_HOME=rejected,
            ):
                self.assertEqual(kiro_config_path(), default_config)

        override = base / "custom-cli.json"
        with Environment(
            LLM_HUD_HOME=str(home),
            LLM_HUD_KIRO_CONFIG=str(override),
            KIRO_HOME=str(profile),
        ):
            self.assertEqual(kiro_config_path(), override)


if __name__ == "__main__":
    unittest.main()
