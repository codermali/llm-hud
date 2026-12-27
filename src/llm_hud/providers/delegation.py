"""Bounded delegation to a previously configured status-line command."""

from __future__ import annotations

import os
import shutil
import signal
import subprocess

from llm_hud.providers.base import DELEGATION_ENV_VAR


def _terminate_tree(process: subprocess.Popen) -> None:
    # A surviving grandchild can keep the output pipe open past the deadline.
    try:
        if os.name == "nt":
            subprocess.run(
                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                check=False,
                timeout=0.5,
            )
        else:
            os.killpg(process.pid, signal.SIGKILL)
            return
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        process.kill()
    except OSError:
        pass


def delegate(raw: bytes, command: str, timeout: float, *, git_bash: bool) -> str:
    if os.environ.get(DELEGATION_ENV_VAR):
        return ""
    argv: str | list[str] = command
    if os.name == "nt" and git_bash:
        bash = shutil.which("bash")
        if bash is None:
            return ""
        argv = [bash, "-c", command]
    extra = {} if os.name == "nt" else {"start_new_session": True}
    try:
        process = subprocess.Popen(
            argv,
            shell=isinstance(argv, str),
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={**os.environ, DELEGATION_ENV_VAR: "1"},
            **extra,
        )
    except (OSError, ValueError):
        return ""
    try:
        stdout, _ = process.communicate(input=raw, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        _terminate_tree(process)
        try:
            process.communicate(timeout=0.5)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        return ""
    return stdout.decode("utf-8", errors="replace").rstrip("\r\n")
