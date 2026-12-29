"""Render Codex quota groups once or as a foreground terminal display."""

from __future__ import annotations

import io
import os
import shutil
import sys
import time
from typing import Callable, TextIO

from llm_hud.codex_app_server import REQUEST_TIMEOUT, AppServerClient, CodexWatchError
from llm_hud.hud import HudSnapshot, render_hud
from llm_hud.preferences import DEFAULT, Style, active_style
from llm_hud.providers.codex_payload import RateLimitGroup as RateLimitGroup
from llm_hud.providers.codex_payload import rate_limit_groups

DEFAULT_INTERVAL = 30.0


def render_rate_limits(
    payload: object,
    *,
    cwd: str | None = None,
    columns: int | None = None,
    color: bool = True,
    style: Style = DEFAULT,
) -> str:
    groups = rate_limit_groups(payload)
    if not groups:
        raise CodexWatchError("Codex returned no ChatGPT quota windows")
    # A model label here identifies a quota group. Keep groups distinguishable.
    if len(groups) > 1 and "model" not in style.header:
        style = style._replace(header=(*style.header, "model"))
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
                style=style,
            )
        )
    return "\n\n".join(blocks)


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
                        style=active_style("codex"),
                    )
                )
                if once:
                    return
                sleep(interval)
    finally:
        display.close()
