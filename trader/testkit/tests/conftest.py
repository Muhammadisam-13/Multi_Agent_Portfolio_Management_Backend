"""The testkit's tests use the same guards as the backend's: no network, no real keys, no backend/.env (rule 4 of CLAUDE.md)."""

from tests.conftest import clean_env, no_network, settings  # noqa: F401  (fixtures re-exported)
