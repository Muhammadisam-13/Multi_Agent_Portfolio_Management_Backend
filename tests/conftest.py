"""Tests never read the real .env: it may point the API at the real database. This runs before any test module imports api.main."""
from pathlib import Path

import api.config

api.config.ENV_FILE = Path(__file__).parent / "no-such.env"
