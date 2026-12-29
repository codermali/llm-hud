import os
from pathlib import Path
import sys


# Keep a developer's display override out of default-output tests and their
# subprocesses. Tests for custom settings provide their own temporary paths.
os.environ.pop("LLM_HUD_CONFIG", None)

SOURCE = Path(__file__).resolve().parents[1] / "legacy/v1" / "src"
if str(SOURCE) not in sys.path:
    sys.path.insert(0, str(SOURCE))
