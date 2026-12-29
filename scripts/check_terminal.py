#!/usr/bin/env python3
"""Exercise real terminal clients with an empty workspace and a disposable home.

Test-only dependencies: pyte, pexpect (POSIX) or pywinpty (Windows).
No parent API keys or client config are passed to the children.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import select
import shutil
import subprocess
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import pyte

ROOT = Path(__file__).resolve().parents[1]

from client_report import BINARY, capture  # noqa: E402


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


@contextmanager
def temporary_home():
    directory = tempfile.TemporaryDirectory(prefix="llm-hud-tui-")
    try:
        yield Path(directory.name).resolve()
    finally:
        # Windows can keep a short-lived handle open after the client exits.
        # Only retry sharing violations and never silently skip cleanup.
        deadline = time.monotonic() + 10
        while True:
            try:
                directory.cleanup()
                break
            except PermissionError as error:
                if (
                    getattr(error, "winerror", None) not in (32, 33)
                    or time.monotonic() >= deadline
                ):
                    raise
                time.sleep(0.25)


class Terminal:
    """Read the rendered screen, including partial cursor-positioned updates."""

    def __init__(self, argv, cwd, env, cols=120):
        size = (40, cols)
        self.screen = pyte.Screen(cols, size[0])
        self.stream = pyte.Stream(self.screen)
        if os.name == "nt":
            from winpty import Backend, PtyProcess

            self.process = PtyProcess.spawn(
                argv, cwd=str(cwd), env=env, dimensions=size, backend=Backend.ConPTY
            )
        else:
            import pexpect

            self.process = pexpect.spawn(
                argv[0],
                argv[1:],
                cwd=str(cwd),
                env=env,
                dimensions=size,
                encoding="utf-8",
                codec_errors="replace",
                echo=False,
            )

    def __enter__(self):
        return self

    def __exit__(self, *_):
        try:
            for _ in range(3):
                if not self.process.isalive():
                    break
                self.send("\x03")
                time.sleep(0.3)
            deadline = time.monotonic() + 5
            while self.process.isalive() and time.monotonic() < deadline:
                time.sleep(0.1)
        finally:
            self.process.close(force=True)

    def send(self, text):
        self.process.write(text)

    def read(self):
        if os.name == "nt":
            if not select.select([self.process.fileobj], [], [], 0.25)[0]:
                return ""
            return self.process.read(32768)
        import pexpect

        try:
            return self.process.read_nonblocking(32768, timeout=0.25)
        except pexpect.TIMEOUT:
            return ""

    def wait(self, description, predicate, timeout=45):
        deadline = time.monotonic() + timeout
        visible = ""
        while time.monotonic() < deadline:
            try:
                self.stream.feed(self.read())
            except EOFError:
                break
            visible = "\n".join(s.rstrip() for s in self.screen.display)
            if predicate(visible):
                return visible
            if not self.process.isalive():
                break
        # The home and prompts are synthetic, but avoid publishing terminal logs.
        markers = (
            "trust",
            "setup",
            "sign in",
            "login",
            "sandbox",
            "error",
            "warning",
            "failed",
            "initializing status line",
            "context",
            "hud-smoke",
            "Codex ·",
        )
        signals = [token for token in markers if token.lower() in visible.lower()]
        raise RuntimeError(
            f"Did not observe {description}. Visible indicators: {signals}"
        )


def environment(home: Path, provider: str, exe: str) -> dict[str, str]:
    env = {
        k: os.environ[k]
        for k in (
            "PATH",
            "SystemRoot",
            "WINDIR",
            "COMSPEC",
            "PATHEXT",
            "LANG",
            "LC_ALL",
            "TMP",
            "TEMP",
            "TMPDIR",
            "ProgramFiles",
            "ProgramFiles(x86)",
        )
        if k in os.environ
    }
    env.update(
        HOME=str(home),
        USERPROFILE=str(home),
        TERM="xterm-256color",
        APPDATA=str(home / "appdata"),
        LOCALAPPDATA=str(home / "local"),
        XDG_CONFIG_HOME=str(home / ".config"),
        XDG_CACHE_HOME=str(home / ".cache"),
        XDG_STATE_HOME=str(home / ".local/state"),
        XDG_DATA_HOME=str(home / ".local/share"),
        CODEX_HOME=str(home / ".codex"),
        KIMI_CODE_HOME=str(home / ".kimi-code"),
        CLAUDE_CONFIG_DIR=str(home / ".claude"),
        DISABLE_AUTOUPDATER="1",
        CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC="1",
        LLM_HUD_HOME=str(home),
        LLM_HUD_STATE_DIR=str(home / ".config/llm-hud"),
    )
    for key in ("claude", "agy", "codex", "kiro", "kimi"):
        env[f"LLM_HUD_{key.upper()}_BIN"] = exe if key == provider else ""
    return env


def check_codex(home: Path, cwd: Path, env: dict[str, str], exe: str):
    from tomllib import loads

    # The footer is a standalone MCP server. Isolate its test from unrelated
    # background marketplace fetches that can outlive the ConPTY session.
    env.update(GIT_ALLOW_PROTOCOL="file", GIT_TERMINAL_PROMPT="0")
    config = home / ".codex/config.toml"
    config.parent.mkdir(exist_ok=True)
    config.write_text(
        '[features]\nplugins = false\n[tui]\nstatus_line = ["current-dir"]\n',
        encoding="utf-8",
    )
    profile = config.with_name("hudtest.config.toml")
    profile.write_text(
        'model_provider = "hudtest"\nmodel = "gpt-5.4"\n'
        '[model_providers.hudtest]\nname = "Local test"\n'
        'base_url = "http://127.0.0.1:9/v1"\nwire_api = "responses"\n',
        encoding="utf-8",
    )
    bash = shutil.which("bash", path=env["PATH"])
    require(bash, "Git Bash or Bash is required")
    launcher = home / ".local/bin" / BINARY.name

    def run(*args):
        subprocess.run(
            args, cwd=ROOT, env=env, check=True, timeout=90, stdin=subprocess.DEVNULL
        )

    env["LLM_HUD_LOCAL_BINARY"] = str(BINARY)
    run(bash, "./install.sh")
    require(launcher.is_file(), "missing managed launcher")
    before = loads(config.read_text(encoding="utf-8"))
    run(str(launcher), "codex-footer", "enable")
    selected = loads(config.read_text(encoding="utf-8"))
    registration = selected["mcp_servers"]["llm-hud"]
    if os.name == "nt":
        require(
            Path(registration["command"]).name.lower() == "llm-hud.exe",
            "native Windows registration must use the Go executable",
        )
    require(registration["args"][-2:] == ["mcp", "codex"], "unexpected MCP command")
    run(str(launcher), "doctor", "--live", "--provider", "codex")
    # A new, empty Windows folder otherwise opens the first-run sandbox setup
    # dialog. Both sessions only need to display the footer.
    argv = [
        exe,
        "--no-daemon",
        "--strict-config",
        "--sandbox",
        "read-only",
        "-p",
        "hudtest",
    ]
    preferences = Path(env["LLM_HUD_STATE_DIR"]) / "config.json"
    preferences.write_text(
        '{"providers":{"codex":{"header":["model","provider","cwd"],"show_effort":false}}}',
        encoding="utf-8",
    )
    with Terminal(argv, cwd, env) as ui:
        ui.wait(
            "custom LLM HUD in the Codex footer",
            lambda s: "gpt-5.4 · Codex" in s and "hud-smoke" in s,
        )
    print("Real Codex TUI displayed the MCP footer.")
    run(str(launcher), "codex-footer", "native")
    native = loads(config.read_text(encoding="utf-8"))
    require(
        "llm-hud" not in native.get("mcp_servers", {}), "managed server left behind"
    )
    with Terminal(argv, cwd, env) as ui:
        ui.wait(
            "native Codex context",
            lambda s: "Context 100% left" in s and "hud-smoke" in s,
        )
    run(str(launcher), "codex-footer", "restore")
    restored = loads(config.read_text(encoding="utf-8"))
    require(
        restored["tui"]["status_line"] == before["tui"]["status_line"],
        "native fields changed",
    )
    require("status_line_provider" not in restored["tui"], "selection not restored")
    run(str(launcher), "uninstall", "--provider", "codex")
    require(
        loads(config.read_text(encoding="utf-8"))["tui"]["status_line"]
        == ["current-dir"],
        "uninstall failed to restore original fields",
    )
    print("Native footer and original configuration restored.")


def _submit(ui, text):
    ui.send(text)
    time.sleep(0.23)
    ui.send("\r")


def hud(cwd, env, *args):
    subprocess.run(
        [str(BINARY), *args],
        env=env,
        cwd=cwd,
        check=True,
        timeout=45,
        stdin=subprocess.DEVNULL,
    )


def check_claude(home, cwd, env, exe, initialized_version=None):
    from terminal_gateway import Gateway

    hud(cwd, env, "install", "--provider", "claude")
    hud(cwd, env, "doctor", "--live", "--provider", "claude")
    prompts = [
        ("Choose the text style", "\r"),
        ("Detected a custom API key", "\x1b[A\r"),
        ("Security notes", "\r"),
        ("Trust this folder?", "\x1b[B\r"),
    ]
    if initialized_version:
        # Simulate a returning user in the temporary HOME. Directory trust and
        # confirmation of the synthetic loopback key still happen in the TUI.
        profile = Path(env["CLAUDE_CONFIG_DIR"]) / ".claude.json"
        profile.write_text(json.dumps({
            "theme": "dark",
            "hasCompletedOnboarding": True,
            "lastOnboardingVersion": initialized_version,
        }), encoding="utf-8")
        prompts = [prompts[3], prompts[1]]
    with Gateway() as gateway:
        env.update(
            ANTHROPIC_BASE_URL=gateway.url, ANTHROPIC_API_KEY="local-llm-hud-only"
        )
        argv = [
            exe,
            "--strict-mcp-config",
            "--setting-sources",
            "user",
            "--no-chrome",
            "--model",
            "claude-sonnet-4-6",
        ]
        with Terminal(argv, cwd, env, cols=88) as ui:
            gateway.start()
            for prompt, reply in prompts:
                current = ui.wait(prompt, lambda text, prompt=prompt: prompt in text)
                if prompt.startswith("Trust"):
                    require(
                        cwd.name in "".join(current.replace("│", "").split())
                        and not any(cwd.iterdir()),
                        "expected empty test workspace",
                    )
                time.sleep(0.25)
                if len(reply) > 1:
                    ui.send(reply[:-1])
                    time.sleep(0.2)
                ui.send("\r")
            ui.wait("Claude footer", lambda s: "Claude ·" in s and cwd.name in s)
            print("Claude Code called the installed renderer before the first turn.")
            seen = []
            for turn in (1, 2):
                if turn == 2:
                    preferences = Path(env["LLM_HUD_STATE_DIR"]) / "config.json"
                    preferences.write_text(
                        '{"providers":{"claude":{"density":"text","header":["provider"]}}}',
                        encoding="utf-8",
                    )
                gateway.turn = turn
                _submit(ui, f"Local display test {turn}")
                current = ui.wait(
                    f"Claude local turn {turn}",
                    lambda s, turn=turn: (
                        f"HUD-REPLY-{turn}" in s
                        and "ctx" in s
                        and "% left" in s
                        and not (seen and seen[-1] in s)
                    ),
                )
                require(
                    turn in gateway.streams, "expected a loopback streaming request"
                )
                pattern = r"ctx\s+[█░]+\s+\d+% left" if turn == 1 else r"ctx \d+% left"
                value = re.search(pattern, current)
                require(value, "unexpected context display density")
                seen.append(value.group())
                print(
                    "Claude local turn",
                    turn,
                    value.group(),
                    "plan windows:",
                    [k for k in ("5h", "7d") if k in current],
                )
            remaining = [int(bar.split()[-2].rstrip("%")) for bar in seen]
            require(0 < remaining[1] < remaining[0] < 100, "context bar did not update")

    hud(cwd, env, "uninstall", "--provider", "claude")

    saved = json.loads((home / ".claude/settings.json").read_bytes())
    require("statusLine" not in saved, "Claude status line not restored")


def check_kimi(home, cwd, env, exe):
    from terminal_gateway import Gateway

    config = home / ".kimi-code/config.toml"
    config.parent.mkdir(exist_ok=True)
    with Gateway() as gateway:
        config.write_text(
            'default_model = "hud-model"\n[providers.local]\ntype="anthropic"\n'
            f'base_url="{gateway.url}"\napi_key="local-llm-hud-only"\n'
            '[models.hud-model]\nprovider="local"\nmodel="claude-sonnet-4-6"\nmax_context_size=200000\n',
            encoding="utf-8",
        )
        toolbar = config.with_name("tui.toml")
        toolbar.write_text(
            '[status_line]\nitems=["model","cwd","tips"]\n', encoding="utf-8"
        )
        original = toolbar.read_bytes()
        hud(cwd, env, "install", "--provider", "kimi")
        require(toolbar.read_bytes() == original, "Kimi install changed the toolbar")
        with Terminal([exe], cwd, env) as ui:
            gateway.start()
            ui.wait(
                "Kimi trust prompt",
                lambda s: "Trust and continue" in s and cwd.name in s,
            )
            require(not any(cwd.iterdir()), "expected empty test workspace")
            ui.send("\r")
            ui.wait(
                "Kimi native footer",
                lambda s: "context:" in s.lower() and cwd.name in s,
            )
            _submit(ui, "Local display test")
            ui.wait(
                "Kimi local reply",
                lambda s: "HUD-REPLY-1" in s and "context:" in s.lower(),
            )
            require(1 in gateway.streams, "expected a loopback streaming request")
            _submit(ui, "/status")
            ui.wait("Kimi status", lambda s: "Context window" in s and cwd.name in s)
            ui.send("\x1b")
            time.sleep(0.3)
            _submit(ui, "/usage")
            ui.wait("Kimi usage", lambda s: "Session usage" in s)
            print("Kimi native footer, local model turn, /status and /usage passed.")
        saved = toolbar.read_bytes()
        hud(cwd, env, "uninstall", "--provider", "kimi")
        require(toolbar.read_bytes() == saved, "Kimi uninstall changed the toolbar")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider", choices=("codex", "claude", "kimi"))
    parser.add_argument(
        "--report", type=Path, help="write a sanitized compatibility JSON report"
    )
    parser.add_argument(
        "--initialized-claude", action="store_true",
        help="test a returning Claude user in an isolated temporary profile",
    )
    args = parser.parse_args()
    if args.initialized_claude and args.provider != "claude":
        parser.error("--initialized-claude only applies to claude")
    with capture(args.report, "terminal", [args.provider]) as report:
        with report.check(args.provider, "terminal"):
            run_terminal(args, report)
        report.finish(args.provider)


def run_terminal(args, report):
    exe = shutil.which(args.provider)
    require(exe, f"{args.provider} was not found on PATH")
    if os.name == "nt":
        require(
            args.provider == "codex" and exe.lower().endswith(".exe"),
            "Windows smoke requires native codex.exe",
        )
    with temporary_home() as home:
        cwd = home / "hud-smoke"
        cwd.mkdir()
        env = environment(home, args.provider, exe)
        Path(env["CODEX_HOME"]).mkdir()
        version = subprocess.run(
            [exe, "--version"],
            cwd=cwd,
            env=env,
            check=True,
            timeout=30,
            capture_output=True,
        )
        banner = (version.stdout.strip() or version.stderr.strip()).decode(
            "utf-8", "replace"
        )
        report.version(args.provider, banner.splitlines()[0] if banner else None)
        print(args.provider, report.results[args.provider]["version"] or "unknown")
        if args.initialized_claude:
            with report.check("claude", "initialized_profile"):
                version = report.results["claude"]["version"]
                require(version, "Claude version unavailable")
                check_claude(home, cwd, env, exe, version)
            return
        {"codex": check_codex, "claude": check_claude, "kimi": check_kimi}[
            args.provider
        ](home, cwd, env, exe)


if __name__ == "__main__":
    main()
