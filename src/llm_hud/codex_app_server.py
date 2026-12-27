"""Lifecycle and stdio transport for the foreground Codex App Server client."""

from __future__ import annotations

import json
import os
import queue
import signal
import subprocess
import threading
import time
from collections import deque
from typing import Any, Callable, TextIO

from llm_hud import __version__

REQUEST_TIMEOUT = 15.0
MAX_PROTOCOL_LINE_CHARS = 1024 * 1024
_EOF = object()


class CodexWatchError(RuntimeError):
    pass


class AppServerClient:
    def __init__(
        self,
        command: str,
        *,
        timeout: float = REQUEST_TIMEOUT,
        popen: Callable[..., Any] = subprocess.Popen,
    ) -> None:
        options: dict[str, Any] = {}
        if os.name == "nt":
            options["creationflags"] = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            options["start_new_session"] = True
        try:
            self._process = popen(
                [command, "app-server"],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                bufsize=1,
                **options,
            )
        except OSError as error:
            raise CodexWatchError(f"cannot start Codex App Server: {error}") from error
        if (
            self._process.stdin is None
            or self._process.stdout is None
            or self._process.stderr is None
        ):
            self.close()
            raise CodexWatchError("Codex App Server did not expose its stdio protocol")

        self._messages: queue.Queue[object] = queue.Queue()
        self._stderr: deque[str] = deque(maxlen=8)
        self._next_id = 1
        threading.Thread(
            target=self._read_stdout, args=(self._process.stdout,), daemon=True
        ).start()
        threading.Thread(
            target=self._read_stderr, args=(self._process.stderr,), daemon=True
        ).start()
        try:
            self._send(
                {
                    "method": "initialize",
                    "id": 0,
                    "params": {
                        "clientInfo": {
                            "name": "llm_hud",
                            "title": "LLM HUD",
                            "version": __version__,
                        }
                    },
                }
            )
            self._response(0, timeout)
            self._send({"method": "initialized", "params": {}})
        except BaseException:
            self.close()
            raise

    def _read_stdout(self, stdout: TextIO) -> None:
        try:
            while line := stdout.readline(MAX_PROTOCOL_LINE_CHARS + 1):
                if len(line) > MAX_PROTOCOL_LINE_CHARS:
                    self._messages.put(
                        CodexWatchError("Codex App Server sent an oversized message")
                    )
                    return
                try:
                    message = json.loads(line)
                except (TypeError, ValueError, RecursionError):
                    continue
                if (
                    isinstance(message, dict)
                    and "id" in message
                    and "method" not in message
                ):
                    self._messages.put(message)
        finally:
            self._messages.put(_EOF)

    def _read_stderr(self, stderr: TextIO) -> None:
        for line in stderr:
            stripped = line.strip()
            if stripped:
                self._stderr.append(stripped[:500])

    def _detail(self) -> str:
        return f": {self._stderr[-1]}" if self._stderr else ""

    def _send(self, message: dict[str, Any]) -> None:
        assert self._process.stdin is not None
        try:
            self._process.stdin.write(
                json.dumps(message, ensure_ascii=True, separators=(",", ":")) + "\n"
            )
            self._process.stdin.flush()
        except (OSError, ValueError) as error:
            raise CodexWatchError(
                f"cannot write to Codex App Server{self._detail()}"
            ) from error

    def _response(self, request_id: int, timeout: float) -> dict[str, Any]:
        deadline = time.monotonic() + timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise CodexWatchError(
                    f"Codex App Server timed out after {timeout:g}s{self._detail()}"
                )
            try:
                message = self._messages.get(timeout=remaining)
            except queue.Empty as error:
                raise CodexWatchError(
                    f"Codex App Server timed out after {timeout:g}s{self._detail()}"
                ) from error
            if message is _EOF:
                code = self._process.poll()
                suffix = f" with exit code {code}" if code is not None else ""
                raise CodexWatchError(
                    f"Codex App Server closed its output{suffix}{self._detail()}"
                )
            if isinstance(message, CodexWatchError):
                raise message
            if not isinstance(message, dict):
                continue
            # The watcher sends one request at a time. No other id can be
            # a response to an outstanding request.
            message_id = message.get("id")
            if type(message_id) is int and message_id == request_id:
                return self._result(message)

    @staticmethod
    def _result(message: dict[str, Any]) -> dict[str, Any]:
        error = message.get("error")
        if isinstance(error, dict):
            detail = error.get("message")
            if isinstance(detail, str) and detail:
                raise CodexWatchError(
                    f"Codex App Server rejected the request: {detail}"
                )
            raise CodexWatchError("Codex App Server rejected the request")
        result = message.get("result")
        if not isinstance(result, dict):
            raise CodexWatchError("Codex App Server returned an invalid response")
        return result

    def read_rate_limits(self, timeout: float = REQUEST_TIMEOUT) -> dict[str, Any]:
        request_id = self._next_id
        self._next_id += 1
        self._send(
            {"method": "account/rateLimits/read", "id": request_id, "params": {}}
        )
        return self._response(request_id, timeout)

    def close(self) -> None:
        process = getattr(self, "_process", None)
        if process is None:
            return
        stdin = getattr(process, "stdin", None)
        if stdin is not None:
            try:
                stdin.close()
            except (OSError, ValueError):
                pass
        if process.poll() is None:
            try:
                if os.name == "nt":
                    process.terminate()
                else:
                    os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                try:
                    if os.name == "nt":
                        process.kill()
                    else:
                        os.killpg(process.pid, signal.SIGKILL)
                except OSError:
                    pass
                try:
                    process.wait(timeout=2)
                except (OSError, subprocess.TimeoutExpired):
                    pass
        self._process = None

    def __enter__(self) -> AppServerClient:
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()
