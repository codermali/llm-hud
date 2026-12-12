from __future__ import annotations

import io
import json
import math
import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable, TextIO

from llm_hud import __version__
from llm_hud.hud import HudSnapshot, UsageWindow, render_hud


DEFAULT_INTERVAL = 30.0
REQUEST_TIMEOUT = 15.0
MAX_PROTOCOL_LINE_CHARS = 1024 * 1024
_EOF = object()


class CodexWatchError(RuntimeError):
    pass


@dataclass(frozen=True)
class RateLimitGroup:
    identifier: str
    name: str | None
    windows: tuple[UsageWindow, ...]


def _number(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    return numeric if math.isfinite(numeric) else None


def _duration_label(minutes: float) -> str:
    rounded = int(minutes)
    if minutes == rounded:
        if rounded % (24 * 60) == 0:
            return f"{rounded // (24 * 60)}d"
        if rounded % 60 == 0:
            return f"{rounded // 60}h"
        return f"{rounded}m"
    return f"{minutes:g}m"


def _window(value: object) -> tuple[float, UsageWindow] | None:
    if not isinstance(value, dict):
        return None
    used = _number(value.get("usedPercent"))
    duration = _number(value.get("windowDurationMins"))
    if used is None or duration is None or duration <= 0:
        return None
    resets_at = _number(value.get("resetsAt"))
    return duration, UsageWindow(
        _duration_label(duration),
        max(0.0, min(100.0, used)),
        resets_at=resets_at,
    )


def _group(value: object, fallback_id: str) -> RateLimitGroup | None:
    if not isinstance(value, dict):
        return None
    identifier = value.get("limitId")
    if not isinstance(identifier, str) or not identifier:
        identifier = fallback_id
    name = value.get("limitName")
    if not isinstance(name, str) or not name.strip():
        name = None
    parsed = [
        window
        for key in ("primary", "secondary")
        if (window := _window(value.get(key))) is not None
    ]
    parsed.sort(key=lambda item: item[0])
    if not parsed:
        return None
    return RateLimitGroup(identifier, name, tuple(item[1] for item in parsed))


def rate_limit_groups(payload: object) -> tuple[RateLimitGroup, ...]:
    if not isinstance(payload, dict):
        return ()
    candidates: dict[str, object] = {}
    by_id = payload.get("rateLimitsByLimitId")
    if isinstance(by_id, dict):
        candidates.update(by_id)
    backward_compatible = payload.get("rateLimits")
    if isinstance(backward_compatible, dict):
        identifier = backward_compatible.get("limitId")
        key = identifier if isinstance(identifier, str) and identifier else "codex"
        candidates.setdefault(key, backward_compatible)

    groups = tuple(
        group
        for identifier, value in candidates.items()
        if (group := _group(value, identifier)) is not None
    )

    def sort_key(group: RateLimitGroup) -> tuple[bool, str]:
        has_five_hour = any(window.label == "5h" for window in group.windows)
        return not has_five_hour, (group.name or group.identifier).casefold()

    return tuple(sorted(groups, key=sort_key))


def render_rate_limits(
    payload: object,
    *,
    cwd: str | None = None,
    columns: int | None = None,
    color: bool = True,
) -> str:
    groups = rate_limit_groups(payload)
    if not groups:
        raise CodexWatchError("Codex returned no ChatGPT quota windows")
    blocks = []
    for index, group in enumerate(groups):
        group_name = group.name
        if group_name is None and group.identifier != "codex":
            group_name = group.identifier
        blocks.append(
            render_hud(
                HudSnapshot(
                    provider="Codex",
                    model=group_name,
                    cwd=cwd if index == 0 else None,
                    windows=group.windows,
                    columns=columns,
                ),
                color=color,
            )
        )
    return "\n\n".join(blocks)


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
        self._pending: dict[object, dict[str, Any]] = {}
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
            for line in stdout:
                if len(line) > MAX_PROTOCOL_LINE_CHARS:
                    self._messages.put(
                        CodexWatchError("Codex App Server sent an oversized message")
                    )
                    continue
                try:
                    message = json.loads(line)
                except (TypeError, ValueError):
                    continue
                if isinstance(message, dict):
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
        pending = self._pending.pop(request_id, None)
        if pending is not None:
            return self._result(pending)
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
            if not isinstance(message, dict) or "id" not in message:
                continue
            message_id = message.get("id")
            if message_id == request_id:
                return self._result(message)
            self._pending[message_id] = message

    @staticmethod
    def _result(message: dict[str, Any]) -> dict[str, Any]:
        error = message.get("error")
        if isinstance(error, dict):
            detail = error.get("message")
            if isinstance(detail, str) and detail:
                raise CodexWatchError(f"Codex App Server rejected the request: {detail}")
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


class _LiveDisplay:
    def __init__(self, stream: TextIO) -> None:
        self.stream = stream
        self.interactive = bool(getattr(stream, "isatty", lambda: False)())
        self.lines = 0

    def _write_chunk(self, chunk: str) -> None:
        if not self.interactive:
            try:
                buffer = self.stream.buffer  # type: ignore[attr-defined]
            except (AttributeError, ValueError):
                buffer = None
            if isinstance(buffer, (io.BufferedIOBase, io.RawIOBase)):
                self.stream.flush()
                buffer.write(chunk.encode("utf-8", errors="replace"))
                buffer.flush()
                return
        try:
            self.stream.write(chunk)
        except UnicodeEncodeError:
            encoding = getattr(self.stream, "encoding", None) or "ascii"
            safe = chunk.encode(encoding, errors="replace").decode(
                encoding, errors="replace"
            )
            self.stream.write(safe)
        self.stream.flush()

    def show(self, rendered: str) -> None:
        if not self.interactive:
            prefix = "\n" if self.lines else ""
            self._write_chunk(f"{prefix}{rendered}\n")
            self.lines = len(rendered.splitlines())
            return
        prefix = ""
        if self.lines:
            prefix = "\r"
            if self.lines > 1:
                prefix += f"\033[{self.lines - 1}A"
            prefix += "\033[J"
        self._write_chunk(f"{prefix}{rendered}")
        self.lines = len(rendered.splitlines())

    def close(self) -> None:
        if self.interactive and self.lines:
            self._write_chunk("\n")
        self.lines = 0


def watch_codex(
    command: str,
    *,
    interval: float = DEFAULT_INTERVAL,
    once: bool = False,
    no_color: bool = False,
    stdout: TextIO | None = None,
    cwd: str | None = None,
    timeout: float = REQUEST_TIMEOUT,
    sleep: Callable[[float], None] = time.sleep,
    client_factory: Callable[..., AppServerClient] = AppServerClient,
) -> None:
    stream = stdout or sys.stdout
    display = _LiveDisplay(stream)
    color = not no_color and display.interactive and not os.environ.get("NO_COLOR")
    if cwd is None:
        try:
            cwd = os.getcwd()
        except OSError:
            cwd = None
    try:
        with client_factory(command, timeout=timeout) as client:
            while True:
                payload = client.read_rate_limits(timeout=timeout)
                columns = (
                    shutil.get_terminal_size((120, 24)).columns
                    if display.interactive
                    else None
                )
                display.show(
                    render_rate_limits(
                        payload,
                        cwd=cwd,
                        columns=columns,
                        color=color,
                    )
                )
                if once:
                    return
                sleep(interval)
    finally:
        display.close()
