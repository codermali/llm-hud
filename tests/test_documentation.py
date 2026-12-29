"""Offline checks for the current release and relative Markdown links."""

from pathlib import Path
import re
import unittest
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[1]
VERSION = (ROOT / "cmd/llm-hud/VERSION").read_text().strip()
RELEASES = "https://github.com/codermali/llm-hud/releases"


class DocumentationTests(unittest.TestCase):
    def test_current_release_links(self):
        for name in ("README.md", "docs/README.md", "docs/installation.md", f"docs/releases/{VERSION}.md"):
            with self.subTest(page=name):
                text = (ROOT / name).read_text(encoding="utf-8")
                if not name.startswith("docs/releases/"):
                    self.assertIn(f"]({RELEASES}/tag/v{VERSION})", text)
                if name != "docs/README.md":
                    downloads = re.findall(re.escape(RELEASES) + r"/download/([^/\s]+)/", text)
                    self.assertEqual(set(downloads), {f"v{VERSION}"})
                    self.assertIn(f"{RELEASES}/download/v{VERSION}/install.sh", text)

    def test_relative_link_targets_exist(self):
        pages = [ROOT / "README.md", ROOT / "CONTRIBUTING.md", *(ROOT / "docs").rglob("*.md")]
        for page in pages:
            text = page.read_text(encoding="utf-8")
            for href in re.findall(r"\]\(([^)\s]+)\)", text):
                link = urlsplit(href)
                if link.scheme or link.netloc or not link.path:
                    continue
                with self.subTest(page=str(page.relative_to(ROOT)), link=href):
                    target = (page.parent / unquote(link.path)).resolve()
                    self.assertTrue(target.is_relative_to(ROOT) and target.exists(), href)
