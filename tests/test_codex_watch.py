from __future__ import annotations

import io
import json
import unittest
from unittest import mock

from llm_hud.codex_watch import (
    AppServerClient,
    CodexWatchError,
    rate_limit_groups,
    render_rate_limits,
    watch_codex,
)
from tests.support import Environment


def quota_payload():
    base = {
        "limitId": "codex",
        "limitName": None,
        "primary": {
            "usedPercent": 3,
            "windowDurationMins": 10080,
            "resetsAt": 1900000000,
        },
        "secondary": None,
    }
    spark = {
        "limitId": "codex_spark",
        "limitName": "Codex Spark",
        "primary": {
            "usedPercent": 24,
            "windowDurationMins": 300,
            "resetsAt": 1900000000,
        },
        "secondary": {
            "usedPercent": 41,
            "windowDurationMins": 10080,
            "resetsAt": 1900000000,
        },
    }
    return {
        "rateLimits": base,
        "rateLimitsByLimitId": {"codex": base, "codex_spark": spark},
    }


class RateLimitRenderingTests(unittest.TestCase):
    def test_named_five_hour_group_renders_first_without_duplicate_base_group(self):
        with Environment(LLM_HUD_HOME="/home/example"):
            rendered = render_rate_limits(
                quota_payload(), cwd="/home/example/project", color=False
            )

        self.assertTrue(rendered.startswith("Codex · Codex Spark · ~/project\n"))
        self.assertIn("5h  ██░░░░░░░░   24% used", rendered)
        self.assertIn("7d  ████░░░░░░   41% used", rendered)
        self.assertIn("\n\nCodex\n7d  ░░░░░░░░░░    3% used", rendered)
        self.assertEqual(rendered.count("3% used"), 1)

    def test_windows_are_sorted_and_arbitrary_durations_get_stable_labels(self):
        groups = rate_limit_groups(
            {
                "rateLimits": {
                    "limitId": "codex",
                    "primary": {"usedPercent": 2, "windowDurationMins": 10080},
                    "secondary": {"usedPercent": 1, "windowDurationMins": 90},
                }
            }
        )
        self.assertEqual([window.label for window in groups[0].windows], ["90m", "7d"])

    def test_unusable_or_missing_windows_are_rejected(self):
        bad_windows = (
            None,
            {},
            {"usedPercent": True, "windowDurationMins": 300},
            {"usedPercent": 2, "windowDurationMins": 0},
            {"usedPercent": float("nan"), "windowDurationMins": 300},
        )
        for window in bad_windows:
            with self.subTest(window=window):
                self.assertEqual(
                    rate_limit_groups(
                        {"rateLimits": {"limitId": "codex", "primary": window}}
                    ),
                    (),
                )
        with self.assertRaisesRegex(CodexWatchError, "no ChatGPT quota windows"):
            render_rate_limits({})

    def test_percentages_are_bounded_before_rendering(self):
        rendered = render_rate_limits(
            {
                "rateLimits": {
                    "limitId": "codex",
                    "primary": {"usedPercent": 120, "windowDurationMins": 300},
                }
            },
            color=False,
        )
        self.assertIn("100% used", rendered)


class _RecordingInput:
    def __init__(self):
        self.text = ""
        self.closed = False

    def write(self, value):
        self.text += value
        return len(value)

    def flush(self):
        pass

    def close(self):
        self.closed = True


class _FakeProcess:
    def __init__(self, stdout: str, stderr: str = ""):
        self.stdin = _RecordingInput()
        self.stdout = io.StringIO(stdout)
        self.stderr = io.StringIO(stderr)
        self.returncode = 0
        self.pid = 12345

    def poll(self):
        return self.returncode

    def wait(self, timeout=None):
        del timeout
        return self.returncode

    def terminate(self):
        self.returncode = -15

    def kill(self):
        self.returncode = -9


class AppServerClientTests(unittest.TestCase):
    def test_initializes_then_reads_rate_limits(self):
        payload = quota_payload()
        output = "\n".join(
            (
                json.dumps({"id": 0, "result": {"userAgent": "test"}}),
                json.dumps({"method": "account/rateLimits/updated", "params": {}}),
                json.dumps({"id": 1, "result": payload}),
            )
        )
        process = _FakeProcess(output)

        with AppServerClient("/opt/codex", timeout=0.5, popen=lambda *a, **k: process) as client:
            result = client.read_rate_limits(timeout=0.5)

        self.assertEqual(result, payload)
        sent = [json.loads(line) for line in process.stdin.text.splitlines()]
        self.assertEqual(sent[0]["method"], "initialize")
        self.assertEqual(sent[0]["params"]["clientInfo"]["name"], "llm_hud")
        self.assertEqual(sent[1], {"method": "initialized", "params": {}})
        self.assertEqual(sent[2]["method"], "account/rateLimits/read")
        self.assertTrue(process.stdin.closed)

    def test_protocol_error_is_reported_without_leaking_the_whole_message(self):
        process = _FakeProcess(
            json.dumps({"id": 0, "error": {"code": 1, "message": "not signed in"}})
        )
        with self.assertRaisesRegex(CodexWatchError, "not signed in"):
            AppServerClient("/opt/codex", timeout=0.5, popen=lambda *a, **k: process)

    def test_closed_output_reports_the_app_server_failure(self):
        process = _FakeProcess(
            json.dumps({"id": 0, "result": {}}) + "\n", "login unavailable\n"
        )
        with AppServerClient("/opt/codex", timeout=0.5, popen=lambda *a, **k: process) as client:
            with self.assertRaisesRegex(CodexWatchError, "closed its output"):
                client.read_rate_limits(timeout=0.5)


class _FakeClient:
    def __init__(self, command, *, timeout):
        self.command = command
        self.timeout = timeout
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        self.closed = True

    def read_rate_limits(self, *, timeout):
        self.timeout = timeout
        return quota_payload()


class WatchTests(unittest.TestCase):
    def test_once_prints_one_plain_snapshot_and_closes_the_client(self):
        clients = []

        def factory(*args, **kwargs):
            client = _FakeClient(*args, **kwargs)
            clients.append(client)
            return client

        output = io.StringIO()
        with (
            Environment(LLM_HUD_HOME="/home/example"),
            mock.patch("llm_hud.hud._now", return_value=1000),
        ):
            watch_codex(
                "/opt/codex",
                once=True,
                stdout=output,
                cwd="/home/example/project",
                client_factory=factory,
            )

        self.assertEqual(len(clients), 1)
        self.assertTrue(clients[0].closed)
        self.assertIn("Codex · Codex Spark · ~/project", output.getvalue())
        self.assertNotIn("\033[", output.getvalue())
        self.assertTrue(output.getvalue().endswith("\n"))

    def test_once_writes_utf8_on_gbk_and_cp1252_pipes(self):
        for encoding in ("gbk", "cp1252"):
            with self.subTest(encoding=encoding):
                raw = io.BytesIO()
                pipe = io.TextIOWrapper(raw, encoding=encoding, errors="strict")
                with (
                    Environment(LLM_HUD_HOME="/home/example"),
                    mock.patch("llm_hud.hud._now", return_value=1000),
                ):
                    watch_codex(
                        "/opt/codex",
                        once=True,
                        stdout=pipe,
                        cwd="/home/example/project",
                        client_factory=_FakeClient,
                    )
                decoded = raw.getvalue().decode("utf-8")
                self.assertIn("Codex · Codex Spark · ~/project", decoded)
                self.assertIn("█", decoded)


if __name__ == "__main__":
    unittest.main()
