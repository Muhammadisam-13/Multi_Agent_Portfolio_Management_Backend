"""Settings from backend/.env (git-ignored) via pydantic-settings.

The .env path is absolute, so the settings are the same whatever directory uvicorn or pytest is started from.
Secrets are SecretStr and never printed. backend/.env.example lists every name with an empty value.
"""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent
ENV_FILE = BACKEND_DIR / ".env"

LLMProvider = Literal["fake", "groq", "gemini", "openrouter", "anthropic", "ollama"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, env_file_encoding="utf-8", extra="ignore")

    # --- language model (all calls go through app/llm) ---
    llm_provider: LLMProvider = "fake"
    llm_model: str = ""
    groq_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    openrouter_api_key: SecretStr | None = None
    anthropic_api_key: SecretStr | None = None
    ollama_url: str = "http://localhost:11434"
    llm_timeout_s: float = Field(60.0, gt=0)         # one model request; raise it for slow local models
    llm_rpm: int = Field(10, ge=0)                   # client-side requests per minute per provider (0 = no limit)
    llm_tpm: int = Field(6000, ge=0)                 # client-side tokens per minute per model (0 = no limit)
    llm_tpd: int = Field(150000, ge=0)               # tokens per day per model, counted in data/cache/llm_usage.json (0 = off)
    llm_fallback_models: str = ""                    # comma-separated models of the same provider, tried in order
    llm_max_output_tokens: int = Field(1200, ge=1)   # largest answer asked of the model, every call
    llm_cache: bool = True                           # answer repeated identical requests from data/cache/llm
    llm_temperature: float = Field(0.2, ge=0, le=2)

    # --- free data sources ---
    reddit_client_id: str = ""
    reddit_client_secret: SecretStr | None = None
    fred_api_key: SecretStr | None = None
    youtube_api_key: SecretStr | None = None
    bluesky_handle: str = ""
    bluesky_app_password: SecretStr | None = None
    contact_email: str = ""          # goes into the scraper User-Agent only if set; never sent elsewhere

    # master switch: False = no network requests to data sources; everything comes from data/cache
    live_fetch: bool = False

    # --- storage and web ---
    data_dir: Path = REPO_ROOT / "data"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"])

    # --- faithfulness thresholds (docs/faithfulness.md); below a threshold: retry once, then lower confidence or abstain ---
    faith_grounding_min: float = Field(0.8, ge=0, le=1)      # share of claims grounded in cited evidence
    faith_flip_min: float = Field(0.6, ge=0, le=1)           # counterfactual flip score
    faith_alignment_min: float = Field(0.7, ge=0, le=1)      # cross-agent alignment score
    faith_consistency_min: float = Field(0.67, ge=0, le=1)   # agreement across repeated / paraphrased judge runs
    faith_consistency_runs: int = Field(3, ge=1)             # k repeated judge runs
    faith_number_tolerance_pct: float = Field(1.0, ge=0)     # a quoted number may differ from the item's value by this %

    @property
    def fallback_models(self) -> list[str]:
        return [m.strip() for m in self.llm_fallback_models.split(",") if m.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
