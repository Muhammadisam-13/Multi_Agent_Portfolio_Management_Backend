"""The testkit (not part of the app). Importing it puts backend/ on sys.path so `import app...` works from the repo root
(run: python -m testkit.<module>, with the project venv active)."""

import sys
from pathlib import Path

_BACKEND = str(Path(__file__).resolve().parent.parent / "backend")
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)
