from __future__ import annotations

import contextlib
import io
import unittest
from pathlib import Path

from llm_hud import _tomllib as tomllib
from llm_hud import __version__
from llm_hud._version import __version__ as source_version
from llm_hud.cli import build_parser


ROOT = Path(__file__).resolve().parents[1] / "legacy/v1"


class VersionMetadataTests(unittest.TestCase):
    def test_package_and_cli_read_the_version_module(self):
        self.assertEqual(__version__, source_version)
        parser = build_parser()
        output = io.StringIO()
        with contextlib.redirect_stdout(output), self.assertRaises(SystemExit) as exit:
            parser.parse_args(["--version"])
        self.assertEqual(exit.exception.code, 0)
        self.assertEqual(output.getvalue().strip(), f"llm-hud {source_version}")

    def test_build_metadata_uses_the_same_version_module(self):
        pyproject = (ROOT / "pyproject.toml").read_text()
        metadata = tomllib.loads(pyproject)
        project = metadata["project"]
        self.assertNotIn("version", project)
        self.assertIn("version", project["dynamic"])
        self.assertEqual(
            metadata["tool"]["setuptools"]["dynamic"]["version"]["attr"],
            "llm_hud._version.__version__",
        )

    def test_build_metadata_supports_python_3_9_and_newer(self):
        metadata = tomllib.loads((ROOT / "pyproject.toml").read_text())
        project = metadata["project"]
        self.assertEqual(project["requires-python"], ">=3.9")
        for minor in range(9, 15):
            self.assertIn(
                f"Programming Language :: Python :: 3.{minor}",
                project["classifiers"],
            )

    def test_build_metadata_uses_pep_639_license_fields(self):
        metadata = tomllib.loads((ROOT / "pyproject.toml").read_text())
        project = metadata["project"]
        self.assertEqual(metadata["build-system"]["requires"], ["setuptools>=77.0.3"])
        self.assertEqual(project["license"], "MIT")
        self.assertEqual(
            project["license-files"],
            ["LICENSE", "src/llm_hud/_vendor/tomli/LICENSE"],
        )
        self.assertFalse(
            any(classifier.startswith("License ::") for classifier in project["classifiers"])
        )


if __name__ == "__main__":
    unittest.main()
