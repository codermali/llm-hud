"""Run the real 1.3.0 -> Go upgrade against isolated CLI settings on POSIX."""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
V1 = ROOT / "legacy/v1"
VERSION = (ROOT / "cmd/llm-hud/VERSION").read_text().strip()
sys.path.insert(0, str(V1 / "src"))
from llm_hud import _tomllib as tomllib  # noqa: E402


@unittest.skipIf(os.name == "nt", "Uses POSIX launcher and shell stubs")
class Upgrade(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(prefix="hud upgrade ")
        self.addCleanup(directory.cleanup)
        home = self.home = Path(directory.name).resolve()
        self.launcher = home / ".local/bin/llm-hud"
        self.state = home / ".config/llm-hud"
        self.records = self.state / "providers"
        self.paths = {
            "claude": home / ".claude/settings.json",
            "agy": home / ".gemini/antigravity-cli/settings.json",
            "codex": home / ".codex/config.toml",
            "kiro": home / ".kiro/settings/cli.json",
            "kimi": home / ".kimi-code/tui.toml",
        }
        fake = home / "fake"
        fake.write_text('#!/bin/sh\necho "local 3.14.0"\n')
        fake.chmod(0o755)
        self.env = {
            "HOME": str(home),
            "PATH": os.environ["PATH"],
            "LLM_HUD_PYTHON": sys.executable,
            "LANG": "en_US.UTF-8",
            "PYTHONDONTWRITEBYTECODE": "1",
            **{f"LLM_HUD_{key.upper()}_BIN": str(fake) for key in self.paths},
        }
        self.original = {
            "claude": {"theme": "dark", "statusLine": {"type": "command", "command": "echo previous", "padding": 1}},
            "codex": {"tui": {"status_line": ["git-branch"], "status_line_provider": {"server": "another", "tool": "foo"}}},
            "agy": {"statusLine": {"command": "echo original", "padding": 3, "stack_with_default": True}},
            "kiro": {"chat.statusLine.tui": {"date": True, "usage": False}},
            "kimi": {"status_line": {"items": ["model", "tips"]}},
        }
        for key, path in self.paths.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            if key == "codex":
                path.write_text('[tui]\nstatus_line=["git-branch"]\nstatus_line_provider={server="another", tool="foo"}\n')
            elif key == "kimi":
                path.write_text('[status_line]\nitems=["model","tips"]\n')
            else:
                path.write_text(json.dumps(self.original[key]))
        self.state.mkdir(parents=True)
        self.style = self.state / "config.json"
        self.style.write_text('{"schema":1, "density":"text"}')

    def invoke(self, *args, code=0, data=b""):
        p = subprocess.run(args, cwd=self.home, env=self.env, input=data, capture_output=True, timeout=45)
        self.assertEqual(p.returncode, code, (args, p.stdout, p.stderr))
        return p.stdout.decode()

    def install_go(self, *args):
        self.env["LLM_HUD_LOCAL_BINARY"] = str(ROOT / "build/llm-hud")
        return self.invoke("sh", ROOT / "install.sh", *args)

    def snapshot(self):
        paths = list(self.paths.values()) + [self.style] + list(self.records.glob("*.json"))
        return {p: (p.read_bytes(), p.stat().st_ino, p.stat().st_mtime_ns) for p in paths}

    def check_original(self):
        for key, path in self.paths.items():
            loads = tomllib.loads if key in ("codex", "kimi") else json.loads
            self.assertEqual(loads(path.read_text()), self.original[key], key)
        self.assertFalse(list(self.records.glob("*.json")))
        self.assertEqual(self.style.read_text(), '{"schema":1, "density":"text"}')

    def test_v1_to_go_with_all_five_records(self):
        self.invoke("sh", V1 / "install.sh")
        self.assertEqual(self.invoke(self.launcher, "--version").strip(), "llm-hud 1.3.0")
        self.invoke(self.launcher, "codex-footer", "enable")
        self.assertEqual(len(list(self.records.glob("*.json"))), 5)
        before = self.snapshot()
        self.install_go()
        self.assertEqual(self.invoke(self.launcher, "--version").strip(), "llm-hud " + VERSION)
        self.assertEqual(self.snapshot(), before)
        self.assertIn("previous", self.invoke(self.launcher, "render", "claude", data=b"{}"))
        self.assertIn("original", self.invoke(self.launcher, "render", "agy", data=b"{}"))
        self.invoke(self.launcher, "install", "--dry-run")
        self.install_go()
        self.assertEqual(self.snapshot(), before)
        report = json.loads(self.invoke(self.launcher, "doctor", "--provider", "codex", "--json"))
        self.assertEqual(report["providers"][0]["recovery"], ["codex", "codex-footer"])
        self.invoke(self.launcher, "codex-footer", "restore")
        self.invoke(self.launcher, "uninstall")
        self.check_original()

    def test_edited_v1_launcher_is_preserved(self):
        self.invoke("sh", V1 / "install.sh")
        before = self.snapshot()
        wrapper = self.launcher.read_text()
        edited = wrapper.replace(" -I -B ", " -X dev -I -B ")
        self.assertNotEqual(edited, wrapper)
        self.launcher.write_text(edited)
        self.env["LLM_HUD_LOCAL_BINARY"] = str(ROOT / "build/llm-hud")
        self.invoke("sh", ROOT / "install.sh", "--binary-only", code=1)
        self.assertEqual(self.launcher.read_text(), edited)
        self.assertEqual(self.snapshot(), before)
        self.assertFalse((self.home / ".local/share/llm-hud/go-backups").exists())

    def test_go_records_are_readable_by_v1(self):
        self.install_go()
        self.invoke(self.launcher, "codex-footer", "enable")
        self.invoke(sys.executable, "-I", "-B", V1 / "bin/llm-hud", "codex-footer", "restore")
        self.invoke(sys.executable, "-I", "-B", V1 / "bin/llm-hud", "uninstall")
        self.check_original()

    def test_kiro_added_after_first_install_survives_downgrade(self):
        for surface in ("tui", "lite"):
            key = "chat.statusLine." + surface
            with self.subTest(surface=surface):
                self.paths["kiro"].write_text("{}")
                legacy = (sys.executable, "-I", "-B", V1 / "bin/llm-hud")
                self.invoke(*legacy, "install", "--provider", "kiro")
                settings = json.loads(self.paths["kiro"].read_text())
                settings[key]["time"] = True
                self.paths["kiro"].write_text(json.dumps(settings))
                self.install_go("--provider", "kiro")
                self.invoke(*legacy, "uninstall", "--provider", "kiro")
                self.assertEqual(json.loads(self.paths["kiro"].read_text()), {key: {"time": True}})

    def test_identical_program_repairs_permissions_after_ownership_check(self):
        self.install_go("--binary-only")
        original = self.launcher.read_bytes()
        self.launcher.chmod(0o600)
        self.install_go("--binary-only")
        self.assertEqual(self.launcher.stat().st_mode & 0o777, 0o700)
        self.assertEqual(self.launcher.read_bytes(), original)
        self.assertEqual(self.invoke(self.launcher, "--version").strip(), "llm-hud " + VERSION)
        self.launcher.rename(self.home / "saved")
        self.launcher.symlink_to(self.home / "saved")
        self.invoke("sh", ROOT / "install.sh", "--binary-only", code=1)
        self.assertTrue(self.launcher.is_symlink())

    def test_download_examples_fail_closed(self):
        fake = self.home / "curl"
        fake.write_text("""#!/bin/sh
for file in "$@"; do :; done
case "$MODE" in
  37) exit 37 ;;
  18) echo 'touch "$HOME/truncated-was-run"' > "$file"; exit 18 ;;
  71) echo 'exit 71' > "$file"; exit 0 ;;
esac
exit 99
""")
        fake.chmod(0o755)
        self.env["PATH"] = str(self.home) + os.pathsep + self.env["PATH"]
        for page in ("README.md", "docs/installation.md", f"docs/releases/{VERSION}.md"):
            snippets = re.findall(r"```(?:ba)?sh\n(.*?)\n```", (ROOT / page).read_text(), re.S)
            downloads = [snippet for snippet in snippets if "curl " in snippet]
            self.assertTrue(downloads, page)
            for snippet in downloads:
                for shell in ("sh", "bash", "zsh"):
                    if shutil.which(shell):
                        for code in (37, 18, 71):
                            with self.subTest(page=page, shell=shell, code=code):
                                self.env["MODE"] = str(code)
                                self.invoke(shell, "-c", snippet, code=code)
                                self.assertFalse(self.launcher.exists())
                                self.assertFalse((self.home / "truncated-was-run").exists())

    def test_install_scope_and_foreign_file(self):
        before = self.snapshot()
        self.invoke("sh", ROOT / "install.sh", "--dry-run", code=1)
        self.assertFalse(self.launcher.exists())
        self.assertEqual(before, self.snapshot())
        self.install_go("--binary-only")
        self.assertEqual(before, self.snapshot())
        self.install_go("--provider", "claude")
        self.assertEqual([p.name for p in self.records.glob("*.json")], ["claude.json"])
        self.invoke(self.launcher, "uninstall", "--provider", "claude")
        self.check_original()
        self.launcher.write_text("another program")
        self.invoke("sh", ROOT / "install.sh", "--binary-only", code=1)
        self.assertEqual(self.launcher.read_text(), "another program")


if __name__ == "__main__":
    unittest.main()
