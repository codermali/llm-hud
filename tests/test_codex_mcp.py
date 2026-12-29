"""Offline status-line contract for the Codex CLI 0.180.0 stdio transport."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from llm_hud.codex_mcp import MAX_LINE, STATE_KEY, URI, serve
from llm_hud.providers.codex import CodexProvider
from llm_hud.providers.codex_payload import STATUSLINE_TOOL
from tests.support import Environment


def request(method, params=None, identifier=1):
    value = {"jsonrpc": "2.0", "method": method, "params": params or {}}
    if identifier is not None:
        value["id"] = identifier
    return json.dumps(value).encode() + b"\n"


def read(state):
    return request(
        "resources/read", {"uri": URI, "_meta": {STATE_KEY: state}}, "read-1"
    )


def responses(data):
    out = io.BytesIO()
    with (
        tempfile.TemporaryDirectory() as directory,
        Environment(LLM_HUD_STATE_DIR=directory),
        mock.patch("subprocess.Popen", side_effect=AssertionError("no app server")),
    ):
        serve(io.BytesIO(data), out)
    return [json.loads(line) for line in out.getvalue().splitlines()]


def tree(reply):
    return json.loads(reply["result"]["contents"][0]["text"])


class CodexMcpTests(unittest.TestCase):
    def test_discovery_and_eof_through_real_launcher(self):
        data = (
            request("initialize", {"protocolVersion": "2025-06-18"}, 0)
            + request("notifications/initialized", identifier=None)
            + request("ping")
            + request("tools/list")
            + request("resources/list")
            + request("resources/templates/list")
            + request("tools/call", {"name": STATUSLINE_TOOL})
            + read({})
        )
        with tempfile.TemporaryDirectory() as directory:
            script = Path(__file__).resolve().parents[1] / "legacy/v1" / "bin" / "llm-hud"
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(script), "mcp", "codex"],
                env={
                    **os.environ,
                    "LLM_HUD_HOME": directory,
                    "LLM_HUD_STATE_DIR": directory,
                    "LLM_HUD_CODEX_BIN": "",
                },
                input=data,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                timeout=10,
            )
            self.assertEqual(list(Path(directory).iterdir()), [])
        self.assertEqual(result.returncode, 0, result.stderr)
        replies = [json.loads(line) for line in result.stdout.splitlines()]
        self.assertEqual(len(replies), 7)
        self.assertEqual(replies[0]["id"], 0)
        self.assertEqual(replies[0]["result"]["protocolVersion"], "2025-06-18")
        self.assertEqual(replies[1]["result"], {})
        tool = replies[2]["result"]["tools"][0]
        self.assertEqual(tool["name"], STATUSLINE_TOOL)
        self.assertEqual(
            tool["_meta"]["openai/ui"]["entrypoints"],
            [{"type": "statusline", "resourceUri": URI}],
        )
        self.assertEqual(replies[3]["result"]["resources"][0]["uri"], URI)
        self.assertEqual(replies[4]["result"]["resourceTemplates"], [])
        self.assertIn("content", replies[5]["result"])
        self.assertEqual(replies[6]["id"], "read-1")
        self.assertEqual(tree(replies[6])["children"], ["Codex"])

    def test_current_thread_only_percentages_reset_and_privacy(self):
        state = {
            "thread": {
                "id": "private-session",
                "name": "private-title",
                "model": {"display_name": "GPT", "reasoning_level": "high"},
                "workspace": {"cwd": "/home/demo/项目"},
                "usage": {"context": {"used_percentage": 18}},
            },
            "account": {
                "rate_limits": [
                    {"limit_id": "unrelated", "primary_limit": {"used_percent": 99}},
                    {
                        "limit_id": "codex",
                        "primary_limit": {"used_percent": 41, "window_minutes": 10080},
                        "secondary_limit": {"used_percent": 24, "window_minutes": 300},
                    },
                ]
            },
        }
        second = {"thread": {"model": {"display_name": "Next\n\x1b"}}}
        with Environment(LLM_HUD_HOME="/home/demo", NO_COLOR="1"):
            first, last = responses(read(state) + read(second))
        body = json.dumps(tree(first), ensure_ascii=False)
        self.assertIn("GPT high · ~/项目", body)
        self.assertIn("82% left", body)
        self.assertIn("24% used", body)
        self.assertIn("41% used", body)
        self.assertLess(body.index("5h"), body.index("7d"))
        for value in ("99%", "private", "color", "\\u001b"):
            self.assertNotIn(value, body)
        self.assertEqual(tree(last)["children"], ["Codex · Next"])

    def test_expired_overage_and_missing_period(self):
        state = {
            "account": {
                "rate_limits": [
                    {
                        "limit_id": "codex",
                        "primary_limit": {"used_percent": 121, "window_minutes": None},
                        "secondary_limit": {
                            "used_percent": 48,
                            "window_minutes": 300,
                            "resets_at": 123,
                        },
                    }
                ]
            }
        }
        with Environment(NO_COLOR=None):
            body = json.dumps(tree(responses(read(state))[0]), ensure_ascii=False)
        self.assertIn("121% used", body)
        self.assertIn("primary", body)
        self.assertIn("red", body)
        self.assertIn("pending", body)
        self.assertNotIn("48%", body)

    def test_bad_or_oversized_input_does_not_poison_next_read(self):
        data = (
            b"{bad\n"
            + b"x" * (MAX_LINE + 1)
            + b"\n"
            + request("unknown")
            + request("resources/read", {"uri": "other"})
            + request("tools/call", {"name": "other"})
            + read({"thread": None, "account": {"rate_limits": [None]}})
        )
        result = responses(data)
        self.assertEqual(
            [item["error"]["code"] for item in result[:-1]],
            [-32700, -32700, -32601, -32602, -32602],
        )
        self.assertEqual(tree(result[-1])["children"], ["Codex"])

    def test_doctor_recognizes_own_selected_server_without_changing_it(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            config = root / "config.toml"
            launcher = root / ("llm-hud.exe" if os.name == "nt" else "llm-hud")
            launcher.touch(mode=0o755)
            original = (
                '[tui]\nstatus_line_provider = {server="hud",tool="'
                + STATUSLINE_TOOL
                + '"}\n'
                "[mcp_servers.hud]\ncommand = "
                + json.dumps(launcher.as_posix())
                + '\nargs = ["mcp", "codex"]\n'
            )
            config.write_text(original, encoding="utf-8")
            provider = CodexProvider()
            with Environment(
                LLM_HUD_CODEX_CONFIG=str(config), LLM_HUD_STATE_DIR=str(root / "state")
            ):
                self.assertTrue(provider.configured()[0])
                self.assertEqual(provider.install("ignored").status, "installed")
                ok, detail = provider.configured()
                self.assertTrue(ok, detail)
                self.assertIn("LLM HUD MCP", detail)
                self.assertEqual(provider.uninstall().status, "uninstalled")
                self.assertEqual(config.read_text(encoding="utf-8"), original)
                launcher.unlink()
                self.assertFalse(provider.configured()[0])
