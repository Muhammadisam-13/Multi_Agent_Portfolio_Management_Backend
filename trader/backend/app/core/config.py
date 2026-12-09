"""Settings from backend/.env (git-ignored) via pydantic-settings.

The .env path is absolute, so the settings are the same whatever directory uvicorn or pytest is started from.
Secrets are SecretStr and never printed. backend/.env.example lists every name with an empty value.
"""

from datetime import date
from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_ROOT = BACKEND_DIR.parent
ENV_FILE = BACKEND_DIR / ".env"

LLMProvider = Literal["fake", "groq", "gemini", "openrouter", "anthropic", "ollama", "openai", "claude_cli", "codex_cli"]
LLMBackend = Literal["local", "claude", "codex"]
PriceSourceName = Literal["psxdata", "psx_dps"]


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
    ollama_num_ctx: int = Field(8192, ge=1)          # Ollama context window (prompt + answer); a longer prompt is cut without an error
    llm_timeout_s: float = Field(60.0, gt=0)         # one model request; raise it for slow local models
    llm_rpm: int = Field(10, ge=0)                   # client-side requests per minute per provider (0 = no limit)
    llm_tpm: int = Field(6000, ge=0)                 # client-side tokens per minute per model (0 = no limit)
    llm_tpd: int = Field(150000, ge=0)               # tokens per day per model, counted in data/cache/llm_usage.json (0 = off)
    llm_fallback_models: str = ""                    # comma-separated models of the same provider, tried in order
    llm_max_output_tokens: int = Field(1200, ge=1)   # largest answer asked of the model, every call
    llm_cache: bool = True                           # answer repeated identical requests from data/cache/llm
    llm_temperature: float = Field(0.2, ge=0, le=2)
    openai_api_key: SecretStr | None = None

    # --- named model backends (Local / Claude / Codex), chosen per debate or with LLM_BACKEND ---
    # LLM_BACKEND empty = LLM_PROVIDER / LLM_MODEL above, exactly as before. "local", "claude" or "codex" = that backend below.
    llm_backend: LLMBackend | Literal[""] = ""
    local_llm_provider: Literal["ollama", "groq", "gemini", "openrouter"] = "ollama"
    local_llm_model: str = ""                        # e.g. qwen3:8b; empty = LLM_MODEL when LLM_PROVIDER is the same provider
    claude_llm_provider: Literal["claude_cli", "anthropic"] = "claude_cli"   # claude_cli = your signed-in Claude Code (Pro/Max)
    claude_llm_model: str = "sonnet"                 # claude_cli takes aliases (sonnet, opus, haiku) or full ids; anthropic needs a full id
    codex_llm_provider: Literal["codex_cli", "openai"] = "codex_cli"         # codex_cli = your signed-in Codex CLI (ChatGPT plan)
    codex_llm_model: str = ""                        # empty = the Codex CLI's own default model; openai needs a model name
    claude_cli_path: str = "claude"
    codex_cli_path: str = "codex"
    codex_reasoning_effort: Literal["", "minimal", "low", "medium", "high", "xhigh"] = ""   # codex_cli only: -c model_reasoning_effort=...; empty = the CLI's own setting
    cli_timeout_s: float = Field(300.0, gt=0)        # one CLI call (the tool starts, thinks and answers): slower than an HTTP call
    cli_schema_flag: bool = False                    # also pass the JSON schema as --json-schema / --output-schema (off: schema in the prompt only)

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

    # --- polite fetching (app/data/fetch) ---
    fetch_min_interval_s: float = Field(5.0, ge=0)   # minimum gap between two live requests
    fetch_timeout_s: float = Field(30.0, gt=0)
    fetch_max_retries: int = Field(3, ge=0)          # retries after the first attempt (timeouts, 5xx, 429)
    fetch_backoff_s: float = Field(2.0, ge=0)        # waits backoff_s, 2x, 4x ... between retries
    fetch_max_age_hours: float = Field(24.0, ge=0)   # a cached page older than this is refreshed when live

    # --- quantitative data (app/data/quant) ---
    price_source: PriceSourceName = "psx_dps"       # primary price source; the other one is the fallback (D22)
    # PSX daily price limit as (start date, percent) entries; the newest entry started on or before a date applies.
    # Source (D28): PSX notice reported by ProPakistani on 2024-05-21: 7.5 % stepping up to 10 % in five fortnightly steps, 27 May to
    # 22 July 2024. The 7.5 % before 27 May 2024 is the notice's "existing level" (its own start date is 2023-11-11, the start of the
    # window we checked, not the date PSX introduced it). No change after July 2024 has been checked; the exact +-10 % moves in the
    # data support 10 % since then. Older values are deliberately absent. In .env as JSON:
    # PRICE_LIMIT_SCHEDULE=[["2023-11-11", 7.5], ["2024-05-27", 8.0], ["2024-06-10", 8.5], ["2024-06-24", 9.0], ["2024-07-08", 9.5], ["2024-07-22", 10.0]]
    price_limit_schedule: list[tuple[date, float]] = Field(default_factory=lambda: [
        (date(2023, 11, 11), 7.5), (date(2024, 5, 27), 8.0), (date(2024, 6, 10), 8.5),
        (date(2024, 6, 24), 9.0), (date(2024, 7, 8), 9.5), (date(2024, 7, 22), 10.0)])
    price_limit_near_fraction: float = Field(0.9, gt=0, le=1)   # "near the limit" = move >= this share of the limit
    jump_tolerance_pct: float = Field(1.0, ge=0)     # a close-to-close move beyond limit + tolerance is a suspected unadjusted event
    adjust_residual_pct: float = Field(5.0, ge=0)    # a jump is back-adjusted only if a clean ratio explains it to within this many % (D27)
    usdpkr_lag_trading_days: int = Field(1, ge=0)    # SBP rate for day D is dated D + this many PSX trading days (D23)
    fred_enabled: bool = False                       # FRED terms forbid caching its data: stays off until the user decides (D24)
    yfinance_enabled: bool = False                   # optional EEM / FM proxies; may fail
    # --- qualitative sources (app/data/qual, D29) ---
    qual_disabled_sources: str = ""                  # comma-separated source ids switched off on top of the registry (never called)
    qual_fetch_pdfs: bool = False                    # download PSX announcement PDFs (text stays local, git-ignored); off by default
    qual_max_pdfs: int = Field(30, ge=0)             # most PDFs downloaded in one run
    gdelt_min_interval_s: float = Field(10.0, ge=0)  # GDELT answered HTTP 429 at 5 s spacing in the first live check (2026-11-12)
    qual_max_pages_per_ticker: int = Field(6, ge=1)  # announcement list pages (50 rows each) read per ticker
    snapshot_name: str = ""                          # snapshot the API serves; empty = the newest one in data/snapshots

    # --- qualitative scoring and signal cards (Prompt 4b, D30; every value below is an assumption written down there) ---
    qual_llm_max_calls: int = Field(10, ge=0)            # hard per-run cap on LLM calls by the rubric scorer
    qual_llm_max_tokens: int = Field(40000, ge=0)        # hard per-run cap on tokens (estimated before each call); Groq free tier ~200,000/day
    qual_llm_batch_size: int = Field(8, ge=1)            # items per rubric call
    qual_llm_max_output_tokens: int = Field(2400, ge=1)  # answer size asked of the model for one batch (a reasoning model needs room)
    qual_llm_recent_days: int = Field(45, ge=0)          # only items this recent (vs the build end) go to the LLM; history is rules only
    qual_lm_path: str = ""                               # your own Loughran-McDonald CSV (academic research use only); empty = off
    qual_finbert: bool = False                           # optional FinBERT scorer (heavy install); not built in, off
    qual_close_cutoff_pkt: str = "13:00"                 # published before this (Pakistan time) on a trading day: tradable at that day's close
    qual_half_life_days: dict[str, float] = Field(default_factory=lambda: {
        "results": 10, "dividend_or_bonus": 10, "rights_issue": 15, "guidance_or_outlook": 15, "management_or_auditor_change": 10,
        "board_meeting_notice": 3, "insider_dealing": 5, "legal_or_regulatory": 15, "merger_or_acquisition": 20,
        "governance_problem": 20, "large_contract": 10, "macro_or_policy": 5, "sector_news": 5, "rumour_or_opinion": 2, "other": 5})
    qual_credibility: dict[str, float] = Field(default_factory=lambda: {
        "psx_results": 1.0, "psx_announcements": 0.9, "dawn_business": 0.7, "gdelt_tone": 0.5, "social": 0.2})
    signals_min_cases: int = Field(20, ge=1)             # fewer events of a type: "not enough history", no expected move
    signals_bootstrap_draws: int = Field(2000, ge=100)   # bootstrap resamples for the 90 % interval (seeded)
    signals_lookback_days: int = Field(90, ge=1)         # cards older than this (calendar days) leave the daily summary
    signals_store: str = ""                              # signal store the API serves (data/cache/signals/<name>); empty = newest

    # --- evidence store, as-of bundles and context selection (Prompt 5, D33) ---
    context_budget_tokens: int = Field(3500, ge=1)       # default token budget of select_context (the rendered lines are costed)
    context_chars_per_token: float = Field(3.0, gt=0)    # token estimate = characters / this (3 = pessimistic for number-heavy text)
    bundle_window_days: int = Field(30, ge=1)            # announcements, news, tone and cards older than this (calendar days) are left out of a bundle
    price_context_days: int = Field(20, ge=1)            # trading days in the one compact price-context item

    # --- the plain bull / bear / judge debate (Prompt 6, D35) ---
    debate_context_budget: int = Field(2200, ge=1)       # tokens of evidence shown to each agent (free tiers limit tokens per minute and per day)
    debate_rounds: int = Field(1, ge=1, le=2)            # 1 = bull and bear once, then the judge; 2 adds one rebuttal round (more tokens)
    debate_max_output_tokens: int = Field(4000, ge=1)    # answer size asked of the model in a debate (a reasoning model thinks first: gpt-oss-120b needed about 3,500 for a judge answer)

    # --- Mizan bridge (FYP integration, D40): read Isam's Mizan snapshots and use Mizan's normalised BM25; defaults keep FaithfulTrader unchanged ---
    evidence_source: Literal["faithful", "mizan"] = "faithful"   # where the evidence store comes from: our snapshot (default) or a Mizan snapshot
    mizan_root: Path = REPO_ROOT.parent                  # the Mizan backend repo root (holds mizan/ and data/snapshots/); trader/ sits inside it
    mizan_snapshots_dir: Path | None = None              # where Mizan snapshots live; empty = <mizan_root>/data/snapshots
    mizan_snapshot_name: str = ""                        # Mizan snapshot in that folder; empty = the newest one
    mizan_evidence_source: str = "files"                 # files or database (D23): where the Mizan snapshot is read from, as in the Mizan API
    mizan_database_url: str = ""                         # Postgres URL for mizan_evidence_source=database (the reader URL is enough)
    mizan_price_cache_ttl_s: float = Field(3600.0, gt=0)  # seconds evidence.prices histories stay in memory (as MIZAN_PRICE_CACHE_TTL_S in the Mizan API)
    debate_question_ranker: Literal["plain", "mizan_normalized"] = "plain"   # how a debate question ranks qualitative items: our plain BM25 or Mizan's stemmed BM25 (D15 there)

    @field_validator("mizan_root", mode="before")
    @classmethod
    def _mizan_root_default(cls, v: object) -> object:
        return REPO_ROOT.parent if v is None or (isinstance(v, str) and not v.strip()) else v     # MIZAN_ROOT= (empty) keeps the default

    @field_validator("mizan_snapshots_dir", mode="before")
    @classmethod
    def _mizan_snapshots_default(cls, v: object) -> object:
        return None if isinstance(v, str) and not v.strip() else v                           # empty = <mizan_root>/data/snapshots

    # --- storage and web ---
    database_url: str = ""                               # empty = SQLite file data/faithful_trader.db (git-ignored); runs of the debate are stored there
    data_dir: Path = REPO_ROOT / "data"
    cors_origins: list[str] = Field(default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"])

    # --- faithfulness layer (Prompt 7, docs/faithfulness.md, D36); every number is a default to confirm ---
    faith_level: Literal["L0", "L1", "L2"] = "L1"            # L0 deterministic checks only; L1 adds one claim-support model call; L2 adds flip and consistency reruns
    faith_retry_threshold: float = Field(0.7, ge=0, le=1)    # composite (weakest check) below this: retry the failing role once with feedback
    faith_abstain_threshold: float = Field(0.4, ge=0, le=1)  # composite still below this after the retry: abstain ("hold: not enough reliable evidence")
    faith_grounding_min: float = Field(0.8, ge=0, le=1)      # per-check minimum: marks the check as failing in the report (the policy acts on the composite)
    faith_flip_min: float = Field(0.6, ge=0, le=1)
    faith_alignment_min: float = Field(0.7, ge=0, le=1)
    faith_consistency_min: float = Field(0.67, ge=0, le=1)
    faith_decision_min: float = Field(0.75, ge=0, le=1)
    faith_consistency_runs: int = Field(3, ge=1)             # L2: k judge reruns (the first on the same input, the others paraphrased and shuffled)
    faith_number_tolerance_pct: float = Field(1.0, ge=0)     # a quoted number may differ from the item's value by this %
    faith_close_score_gap: float = Field(1.5, ge=0)          # |bull_score - bear_score| below this is "close" (the judge prompt's own abstain rule)
    faith_low_confidence: float = Field(0.5, ge=0, le=1)     # a close gap requires confidence at or below this, or an abstention
    faith_large_score_gap: float = Field(3.0, ge=0)          # an abstention with scores this far apart is inconsistent
    faith_flip_control: bool = True                          # L2: also remove the same number of tokens of uncited evidence (the control)
    faith_flip_move_change_pct: float = Field(1.0, ge=0)     # L2: an expected move shifted by more than this many percentage points counts as a changed decision
    # Prompt 7b (D37)
    contested_policy: Literal["hold", "adopt"] = "hold"      # a retry that ends in another direction than the plain debate: hold = mark the run contested and hold; adopt = use the re-checked answer
    faith_token_budget: int = Field(0, ge=0)                 # tokens the layer may spend in one run (0 = no per-run cap; the daily LLM_TPD left is always respected); L2 is not started unless it fits

    # --- portfolio builder, paper portfolio and outcome tracker (Prompt 8, docs/portfolio.md, D38); every value is OUR default, to confirm ---
    max_debates: int = Field(3, ge=0, le=10)                 # debates per suggestion (held stocks first, then the shortlist); each costs about 20,000 tokens
    buy_confidence_min: float = Field(0.6, ge=0, le=1)       # a BUY needs a final "up" prediction, not abstained, not contested, with at least this confidence
    sell_confidence_min: float = Field(0.6, ge=0, le=1)      # a held stock is SOLD on a final "down" prediction with at least this confidence
    liquidity_max_share: float = Field(0.05, gt=0, le=1)     # an order may be at most this share of the 20-day median traded value
    lot_size_psx: int = Field(1, ge=1)                       # shares per lot on PSX: TO CONFIRM against the PSX rules
    tick_size_pkr: float = Field(0.01, gt=0)                 # price step on PSX: TO CONFIRM (PSX tick sizes may depend on the price)
    fee_broker_pct: float = Field(0.15, ge=0)                # broker commission per side, % of the traded value: TO CONFIRM with your broker
    fee_broker_min_per_share_pkr: float = Field(0.03, ge=0)  # minimum commission per share per side (the higher of the two applies): TO CONFIRM
    fee_sales_tax_on_commission_pct: float = Field(15.0, ge=0)   # provincial sales tax on the commission: TO CONFIRM
    fee_exchange_clearing_pct: float = Field(0.02, ge=0)     # exchange, clearing and depository charges per side, % of value: TO CONFIRM
    fee_cvt_pct: float = Field(0.02, ge=0)                   # capital value tax on purchases, % of value: TO CONFIRM
    sim_draws: int = Field(10000, ge=100)                    # block-bootstrap draws of the portfolio simulation
    sim_block_days: int = Field(5, ge=1)                     # block length in trading days (>= the horizon: one draw = one historical stretch)
    sim_seed: int = 20261114                                 # fixed seed: the same inputs give the same simulation
    history_lookback_days: int = Field(250, ge=30)           # trading days of history for the path statistics, correlations and the simulation (= the base rate's)
    target_unlikely_share: float = Field(0.3, ge=0, le=1)    # a target reached (before the stop) in fewer past windows than this is "unlikely historically"
    suggest_stored_only: bool = False                        # true: /suggest never calls a model; only stored debate runs are used
    suggest_accept_older_templates: bool = False             # true: a stored run made with OLDER prompt templates may be used (the pick says so)

    # --- advisor data (B1, docs/advisor/advisor-data-map.md); defaults to confirm ---
    scoring_min_days: int = Field(250, ge=1)                 # a ticker is in the SCORING universe with at least this many trading days of prices up to as_of

    # --- advisor scorecard, goals and risk bands (B2, docs/advisor/advisor-scorecard.md); every value is a starting value, TEAM TO CONFIRM ---
    # Goal -> family weights (advisor-plan.md section 2, advisor-plan-v2.md). Families with no data are left out and the rest renormalised.
    advisor_goal_weights: dict[str, dict[str, float]] = Field(default_factory=lambda: {
        "preserve": {"risk": 40, "liquidity": 20, "quality": 20, "income": 20},
        "income": {"income": 40, "quality": 25, "risk": 20, "liquidity": 15},
        "growth": {"trend": 30, "quality": 30, "value": 15, "risk": 15, "liquidity": 10},
        "stability": {"risk": 50, "liquidity": 25, "trend": 25},
        "balanced": {"risk": 1, "liquidity": 1, "trend": 1, "income": 1, "quality": 1, "value": 1},
    })
    # Risk band of a PORTFOLIO per level, annual % (volatility from daily returns x sqrt(250); worst drawdown over the last year).
    # Calibrated 2026-12-09 (D45, docs/advisor/advisor-calibration.md): the 5th to 95th percentile of the rolling 250-day volatility and drawdown
    # of four reference portfolios on evidence.prices to 2026-12-08, split into thirds (risk only, never returns). B2's values were 8-16 / 8-20,
    # 12-22 / 15-30, 18-32 / 25-45. Still team to confirm.
    advisor_risk_bands: dict[str, dict[str, float]] = Field(default_factory=lambda: {
        "conservative": {"vol_low": 12.0, "vol_high": 17.5, "drawdown_low": 8.0, "drawdown_high": 17.5},
        "moderate": {"vol_low": 17.5, "vol_high": 23.5, "drawdown_low": 17.5, "drawdown_high": 27.5},
        "aggressive": {"vol_low": 23.5, "vol_high": 29.0, "drawdown_low": 27.5, "drawdown_high": 37.5},
    })
    advisor_stability_band_point: float = Field(0.5, ge=0, le=1)   # goal stability narrows the PORTFOLIO band: volatility cap at vol_low + this x (vol_high - vol_low)
    # Stock filters of the goals stability (vol_250) and preserve (max_drawdown_1y), D46: the share of the scoring universe at as_of each level
    # keeps (the stocks with the lowest values). Calibrated to the universe's own distribution, not to a portfolio band; team to confirm.
    advisor_filter_keep_share: dict[str, dict[str, float]] = Field(default_factory=lambda: {
        "stability": {"conservative": 1 / 3, "moderate": 1 / 2, "aggressive": 2 / 3},
        "preserve": {"conservative": 1 / 3, "moderate": 1 / 2, "aggressive": 2 / 3},
    })
    # Sector proxy (D46): correlation of 1-year daily returns after removing the market's move (the equal-weight return of the scoring universe).
    advisor_cluster_min_corr: float = Field(0.3, ge=-1, le=1)      # sector proxy: groups merge while their average residual correlation is >= this (0.5 until D46 follow-up, 2026-12-09)
    advisor_cluster_max_share: float = Field(0.2, gt=0, le=1)      # no proxy group may hold more than this share of the scored stocks
    advisor_cluster_cap_step: float = Field(0.01, gt=0, le=0.5)    # if a group would be larger, the threshold is raised in these steps until none is
    advisor_cluster_min_overlap: int = Field(120, ge=2)            # fewer common return days than this: the pair counts as uncorrelated
    advisor_low_volume_fraction: float = Field(0.2, gt=0, le=1)    # a low-volume day: volume below this share of the 250-day median volume
    advisor_stale_days: int = Field(5, ge=0)                       # stale price: the last trade is more than this many calendar days before as_of
    advisor_gap_days: int = Field(10, ge=1)                        # a gap: two consecutive price rows more than this many calendar days apart

    # --- advisor starter portfolio (B3a, docs/advisor/advisor-starter.md, D47); every value is a starting value, TEAM TO CONFIRM ---
    advisor_starter_max_fee_share_pct: float = Field(1.0, gt=0, le=100)   # a stock whose round-trip fees exceed this % of the position's value is too costly
    advisor_starter_min_position_pkr: float = Field(25_000, gt=0)          # smallest sensible position (the fee schedule has no fixed per-order part)
    advisor_starter_max_per_group: int = Field(2, ge=1)                    # most picks from one sector-proxy group (a proxy, not a sector)
    advisor_starter_min_joint_days: int = Field(120, ge=20)                # fewer common return days: correlation unknown (skip), covariance unstable
    advisor_starter_max_cov_condition: float = Field(1e6, gt=1)            # covariance condition number above this: unstable, inverse volatility instead
    advisor_starter_composite_min: float = Field(0.4, ge=0, le=1)          # a pick whose debate composite is below this is swapped for the next candidate
    advisor_starter_tranches: int = Field(3, ge=2, le=3)                   # beginners: buy in this many tranches (a suggestion, not executed)
    advisor_starter_tranche_weeks: int = Field(2, ge=1)                    # weeks between two tranches
    advisor_starter_topup_months: int = Field(3, ge=0, le=12)              # a monthly top-up is shown as this many extra monthly tranches
    advisor_starter_sim_draws: int = Field(2000, ge=100)                   # bootstrap draws (memory grows with draws x days x stocks)
    advisor_starter_not_debated_shown: int = Field(10, ge=0)               # how many "scored by code, not debated" stocks are listed
    # Trading days simulated per horizon; at most the history used (HISTORY_LOOKBACK_DAYS), so 1-3 years and 3+ years simulate one year and say so.
    advisor_starter_horizon_days: dict[str, int] = Field(default_factory=lambda: {"under_1y": 125, "1_3y": 250, "3y_plus": 250})
    # Weighting method per risk level: blend, min_variance or inverse_vol, each capped at the level's max_weight. D49 (Shahzeb, 2026-12-09): P2 is
    # the default again: minimum variance at conservative and moderate, inverse volatility at aggressive. On real prices (2026-12-08) P2 kept the
    # levels ordered and all three plans in their bands, while D48's blend put moderate 0.52 points above its band. The blend stays an option
    # (set a level to "blend"; ADVISOR_STARTER_MV_SHARE is its share of minimum variance, 100 / 50 / 0 %).
    advisor_starter_weights: dict[str, str] = Field(default_factory=lambda: {"conservative": "min_variance", "moderate": "min_variance",
                                                                             "aggressive": "inverse_vol"})
    advisor_starter_mv_share: dict[str, float] = Field(default_factory=lambda: {"conservative": 1.0, "moderate": 0.5, "aggressive": 0.0})
    # Starter-only override of app/portfolio/risk.py's max_stocks per level (D48 P3): conservative 8, so 8 x its 10 % cap can fill the 80 %
    # investable part; levels not listed keep risk.py's value. The per-stock caps are unchanged.
    advisor_starter_max_stocks: dict[str, int] = Field(default_factory=lambda: {"conservative": 8})
    # D49: a plan above its risk band is retried once with the same picks, weights scaled so it aims at this share of the band's upper edges
    # (volatility and worst drawdown); the rest stays in cash. False: no retry (the plan is marked not recommended at once). Team to confirm.
    advisor_starter_vol_retry: bool = True
    advisor_starter_vol_retry_share: float = Field(0.95, gt=0, lt=1)
    # Advisor B3b (D49): the route POST /advise/starter. Warm the newest as_of in the background when the API starts (a failure never stops startup);
    # a request waits at most ADVISOR_WARM_WAIT_S for a warm-up still running. New debates per starter plan (stored runs do not count), their level
    # and horizon (a debate looks 1, 2 or 5 trading days ahead; the starter's horizon is longer, and the reply says so). Team to confirm.
    advisor_warm_on_start: bool = True
    advisor_warm_wait_s: float = Field(120.0, ge=0)
    advisor_starter_max_new_debates: int = Field(3, ge=0, le=10)
    advisor_starter_debate_level: Literal["L0", "L1", "L2"] = "L1"
    advisor_starter_debate_horizon_days: Literal[1, 2, 5] = 5
    advisor_explain_max_words: int = Field(120, ge=30, le=400)     # the checked explanation (one short model call)
    # Advisor B4 (D50): Q2 Analysis as an advisor, POST /advise/stock. The stock and its candidates are debated at this level and horizon (stored
    # runs first); at most this many NEW debates per question (the stock included; stored runs do not count). The top ADVISOR_STOCK_CANDIDATES by
    # fit score are looked at, at most ADVISOR_STOCK_DESTINATIONS are offered. "Move a small part" moves this share of the position (0.10 to 0.20;
    # 0.10, the smallest move, by default). A candidate or the stock needs this faithfulness composite. DEBATABLE_FIRST (D51, default true): keep
    # only debatable stocks before taking the top N (only 25 of 100 stocks can be debated, and on demo-v5 most top-ranked stocks are not
    # debatable, so the literal order, top N first, could leave no destination); false restores the literal order. Team to confirm.
    advisor_stock_debate_level: Literal["L0", "L1", "L2"] = "L2"
    advisor_stock_debate_horizon_days: Literal[1, 2, 5] = 5
    advisor_stock_max_new_debates: int = Field(3, ge=0, le=10)
    advisor_stock_candidates: int = Field(5, ge=1, le=20)
    advisor_stock_destinations: int = Field(2, ge=1, le=5)
    advisor_stock_move_share: float = Field(0.10, ge=0.10, le=0.20)
    advisor_stock_composite_min: float = Field(0.4, ge=0, le=1)
    advisor_stock_debatable_first: bool = True
    # Advisor B5 (D52): Q3 portfolio advisor, POST /advise/portfolio. Trades that need a debate (every buy) are debated at this level and horizon
    # (stored runs first); at most K new debates per review: K_INTERACTIVE for an interactive review, K_DEEP for a deep review and for "check these
    # too". TURNOVER_MAX: buys and sales together, as a share of equity before the trades. CANDIDATES: new stocks looked at (top N by fit score after
    # the screens, debatable only); NEW_STOCKS: destinations per candidate portfolio. RISK_SHARE_MULT: a holding is flagged when its share of the
    # portfolio's risk is above this x the level's weight cap. Team to confirm.
    advisor_portfolio_debate_level: Literal["L0", "L1", "L2"] = "L2"
    advisor_portfolio_debate_horizon_days: Literal[1, 2, 5] = 5
    advisor_portfolio_k_interactive: int = Field(3, ge=0, le=20)
    advisor_portfolio_k_deep: int = Field(8, ge=0, le=30)
    advisor_portfolio_turnover_max: float = Field(0.30, gt=0, le=1)
    advisor_portfolio_candidates: int = Field(5, ge=1, le=20)
    advisor_portfolio_new_stocks: dict[str, int] = Field(default_factory=lambda: {"balanced": 2, "goal_focused": 3})
    advisor_portfolio_composite_min: float = Field(0.4, ge=0, le=1)
    advisor_portfolio_risk_share_mult: float = Field(2.0, gt=0)

    @field_validator("advisor_goal_weights")
    @classmethod
    def _goal_weights_ok(cls, v):
        from app.advisor.goals import validate_goal_weights        # one place for the goal and family names

        return validate_goal_weights(v)

    @field_validator("advisor_filter_keep_share")
    @classmethod
    def _keep_share_ok(cls, v):
        from app.advisor.goals import validate_keep_share

        return validate_keep_share(v)

    @field_validator("advisor_starter_horizon_days")
    @classmethod
    def _starter_horizons_ok(cls, v):
        from app.advisor.starter import validate_horizon_days

        return validate_horizon_days(v)

    @field_validator("advisor_starter_weights")
    @classmethod
    def _starter_weights_ok(cls, v):
        from app.advisor.starter import validate_weight_methods

        return validate_weight_methods(v)

    @field_validator("advisor_starter_mv_share")
    @classmethod
    def _starter_mv_share_ok(cls, v):
        from app.advisor.starter import validate_mv_share

        return validate_mv_share(v)

    @field_validator("advisor_portfolio_new_stocks")
    @classmethod
    def _portfolio_new_stocks_ok(cls, v):
        if set(v) != {"balanced", "goal_focused"}:
            raise ValueError("ADVISOR_PORTFOLIO_NEW_STOCKS needs exactly the keys balanced and goal_focused")
        for k, x in v.items():
            if int(x) != x or not 0 <= int(x) <= 10:
                raise ValueError(f"ADVISOR_PORTFOLIO_NEW_STOCKS[{k}] must be a whole number from 0 to 10, got {x!r}")
        return {k: int(x) for k, x in v.items()}

    @field_validator("advisor_starter_max_stocks")
    @classmethod
    def _starter_max_stocks_ok(cls, v):
        from app.advisor.starter import validate_max_stocks

        return validate_max_stocks(v)

    @field_validator("advisor_risk_bands")
    @classmethod
    def _risk_bands_ok(cls, v):
        from app.advisor.riskband import validate_bands

        return validate_bands(v)

    @field_validator("price_limit_schedule")
    @classmethod
    def _schedule_ok(cls, v):
        from app.data.quant.limits import PriceLimitSchedule      # validates: non-empty, positive, unique dates

        PriceLimitSchedule(v)
        return sorted(v)

    @property
    def price_limit_pct(self) -> float:
        """The current (newest) price limit percent."""
        return self.price_limit_schedule[-1][1]

    @property
    def disabled_sources(self) -> set[str]:
        return {m.strip() for m in self.qual_disabled_sources.split(",") if m.strip()}

    @property
    def fallback_models(self) -> list[str]:
        return [m.strip() for m in self.llm_fallback_models.split(",") if m.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()
