from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from llm_hud.cli import build_parser
from llm_hud.codex_mcp import render_tree
from llm_hud.codex_watch import render_rate_limits
from llm_hud.hud import ANSI_RE, HudSnapshot, UsageWindow, _display_width, render_hud
from llm_hud.preferences import (
    DEFAULT,
    MAX_CONFIG_BYTES,
    PreferenceError,
    Style,
    read_styles,
)
from llm_hud.providers import agy, claude
from tests.support import Environment


class AppearanceTests(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.path = self.root / "config.json"
        stack.enter_context(
            Environment(
                LLM_HUD_CONFIG=None,
                LLM_HUD_STATE_DIR=str(self.root),
                NO_COLOR=None,
            )
        )
        self.sample = HudSnapshot(
            "Claude",
            model="Opus",
            effort="high",
            cwd="/private",
            windows=(
                UsageWindow("ctx", remaining=82),
                UsageWindow("5h", 55),
                UsageWindow("7d", 98),
                UsageWindow("12h", 11),
            ),
        )

    def preview(self, *args):
        parsed = build_parser().parse_args(["preview", *args])
        out, err = io.StringIO(), io.StringIO()
        with (
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
            mock.patch(
                "subprocess.Popen", side_effect=AssertionError("client started")
            ),
            mock.patch("socket.socket", side_effect=AssertionError("network access")),
        ):
            code = parsed.handler(parsed)
        return code, out.getvalue(), err.getvalue()

    def test_nested_inheritance_including_palette(self):
        self.assertEqual(read_styles()["agy"], DEFAULT)
        self.path.write_text(
            json.dumps(
                {
                    "schema": 1,
                    "header": ["model", "provider"],
                    "density": "text",
                    "colors": {"accent": "cyan", "normal": "blue", "warning": "white"},
                    "providers": {
                        "claude": {
                            "colors": {"critical": "magenta"},
                            "show_effort": False,
                            "windows": ["7d", "ctx", "5h"],
                        }
                    },
                }
            )
        )
        styles = read_styles()
        output = render_hud(self.sample, style=styles["claude"])
        self.assertEqual(
            ANSI_RE.sub("", output),
            "Opus · Claude\n7d 98% used  ctx 82% left  5h 55% used",
        )
        for code in ("1;36", "35", "34", "37"):
            self.assertIn(f"\033[{code}m", output)
        self.assertEqual(styles["agy"].colors.critical, "red")
        self.assertTrue(styles["codex"].show_effort)

    def test_filters_empty_values_and_stale_age(self):
        style = Style(
            header=(), windows=("other", "ctx"), color=False, density="compact"
        )
        line = render_hud(self.sample, style=style)
        self.assertEqual(line, "12h █░░░░ 11% used  ctx ████░ 82% left")
        self.assertEqual(
            render_hud(self.sample, style=style._replace(windows=("spend",))), "--"
        )
        stale = HudSnapshot("Claude", windows=(UsageWindow("5h", 87, 1900000000, 300),))
        text = render_hud(
            stale, color=False, style=Style(show_reset=False, show_age=False)
        )
        self.assertNotIn("↻", text)
        self.assertNotIn("·5m", text)
        self.assertIn("87% used", text)

    def test_invalid_files_never_break_the_status_line(self):
        invalid = [
            "[]",
            "{",
            '{"schema":true}',
            '{"schema":2}',
            '{"density":"wide"}',
            '{"color":0}',
            '{"show_reset":"no"}',
            '{"header":[],"windows":[]}',
            '{"header":["cwd","cwd"]}',
            '{"windows":[{}]}',
            '{"providers":{"kiro":{}}}',
            '{"colors":{"normal":"38;5;42"}}',
            '{"providers":{"claude":{"colour":true}}}',
            '{"color":true,"color":false}',
            '{"header":["secret"]}',
            " " * (MAX_CONFIG_BYTES + 1),
        ]
        for contents in invalid:
            with self.subTest(data=contents[:60]):
                self.path.write_text(contents)
                with self.assertRaises(PreferenceError):
                    read_styles()
                self.assertEqual(agy.render(b"{}", color=False), "Antigravity")
        self.assertEqual(self.preview()[0], 1)
        self.assertEqual(self.preview("--config", str(self.root))[0], 1)
        self.assertEqual(self.preview("--config", str(self.root / "missing"))[0], 1)

    def test_live_calls_use_the_file_without_restarting(self):
        payload = b'{"model":{"display_name":"sample"},"context_window":{"remaining_percentage":82}}'
        self.path.write_text('{"header":[],"color":false,"density":"text"}')
        for renderer in (claude.render, agy.render):
            self.assertEqual(renderer(payload), "ctx 82% left")
        state = {"thread": {"usage": {"context": {"used_percentage": 18}}}}
        tree = render_tree(state)
        self.assertNotIn("color", json.dumps(tree))
        self.assertIn("ctx 82% left", json.dumps(tree))
        self.path.write_text('{"colors":{"normal":"blue"},"windows":["ctx"]}')
        self.assertIn("blue", json.dumps(render_tree(state)))
        with Environment(NO_COLOR="1"):
            self.assertNotIn("color", json.dumps(render_tree(state)))

    def test_preview_does_not_read_user_status_commands_or_write_files(self):
        (self.root / "providers").mkdir()
        (self.root / "providers" / "claude.json").write_text("invalid!")
        with Environment(COLUMNS="9999"):
            code, text, err = self.preview("--columns", "80", "--no-color")
        self.assertEqual((code, err), (0, ""))
        self.assertEqual(len(text.strip().split("\n\n")), 4)
        for value in ("Claude", "Antigravity", "Codex", "47 left", "82% left", "spend"):
            self.assertIn(value, text)
        self.assertNotIn("\033", text)
        self.assertTrue(all(_display_width(line) <= 80 for line in text.splitlines()))
        self.assertEqual(len(list(self.root.rglob("*"))), 2)

    def test_explicit_config_wins_and_overrides_are_local(self):
        self.path.write_text(
            '{"density":"text","providers":{"agy":{"header":["model"]}}}'
        )
        with Environment(LLM_HUD_CONFIG=str(self.root / "missing"), NO_COLOR="1"):
            self.assertEqual(self.preview("agy")[0], 1)
            code, text, err = self.preview(
                "--provider", "agy", "--config", str(self.path)
            )
            self.assertEqual((code, err), (0, ""))
            self.assertTrue(text.startswith("Gemini high\n"))
            self.assertNotIn("█", text)
            self.assertNotIn("\033", text)
        self.assertEqual(self.preview("--width", "0")[0], 2)
        self.assertIn("Claude", self.preview("claude")[1])

    def test_all_layouts_fit_narrow_terminals(self):
        from llm_hud.preview import preview

        for density in ("auto", "compact", "text"):
            self.path.write_text(
                json.dumps({"density": density, "header": ["cwd", "model", "provider"]})
            )
            styles = read_styles()
            for width in range(1, 121):
                text = preview("all", styles, width, True)
                self.assertTrue(
                    all(_display_width(s) <= width for s in text.splitlines()),
                    (width, text),
                )
                if density == "text":
                    self.assertNotIn("░", text)
                    self.assertNotIn("█", text)

    def test_watch_preserves_multiple_group_labels(self):
        data = {
            "rateLimitsByLimitId": {
                k: {"primary": {"usedPercent": 23}} for k in ("first", "second")
            }
        }
        output = render_rate_limits(
            data, style=Style(header=(), density="text", color=False)
        )
        for name in ("first", "second"):
            self.assertIn(name, output)
        self.assertNotIn("█", output)
