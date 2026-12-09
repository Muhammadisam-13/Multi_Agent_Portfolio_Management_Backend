from pathlib import Path

from app.core.config import ENV_FILE, Settings

ENV_EXAMPLE = Path(__file__).resolve().parents[1] / ".env.example"
NON_SECRET_DEFAULTS = {"LOCAL_LLM_PROVIDER": "ollama", "CLAUDE_LLM_PROVIDER": "claude_cli", "CLAUDE_LLM_MODEL": "sonnet",
                       "CODEX_LLM_PROVIDER": "codex_cli", "CLAUDE_CLI_PATH": "claude", "CODEX_CLI_PATH": "codex", "CLI_TIMEOUT_S": "300",
                       "CLI_SCHEMA_FLAG": "false",
                       "MIZAN_EVIDENCE_SOURCE": "database",     # teammates read the central Postgres (Mizan D23); the code default stays "files"
                       "LLM_PROVIDER": "fake", "OLLAMA_URL": "http://localhost:11434", "OLLAMA_NUM_CTX": "8192", "LIVE_FETCH": "false",
                       "LLM_TIMEOUT_S": "60", "LLM_RPM": "10", "LLM_CACHE": "true", "LLM_TEMPERATURE": "0.2",
                       "LLM_TPM": "6000", "LLM_TPD": "150000", "LLM_MAX_OUTPUT_TOKENS": "1200",
                       "FETCH_MIN_INTERVAL_S": "5", "FETCH_TIMEOUT_S": "30", "FETCH_MAX_RETRIES": "3", "FETCH_BACKOFF_S": "2",
                       "FETCH_MAX_AGE_HOURS": "24", "PRICE_SOURCE": "psx_dps", "PRICE_LIMIT_SCHEDULE": '[["2023-11-11", 7.5], ["2024-05-27", 8.0], ["2024-06-10", 8.5], ["2024-06-24", 9.0], ["2024-07-08", 9.5], ["2024-07-22", 10.0]]', "ADJUST_RESIDUAL_PCT": "5.0",
                       "PRICE_LIMIT_NEAR_FRACTION": "0.9", "JUMP_TOLERANCE_PCT": "1.0", "USDPKR_LAG_TRADING_DAYS": "1",
                       "FRED_ENABLED": "false", "QUAL_FETCH_PDFS": "false", "YFINANCE_ENABLED": "false",
                       # Prompt 4b scoring defaults (non-secret, D30)
                       "QUAL_LLM_MAX_CALLS": "10", "QUAL_LLM_MAX_TOKENS": "40000", "QUAL_LLM_BATCH_SIZE": "8",
                       "QUAL_LLM_MAX_OUTPUT_TOKENS": "2400", "QUAL_LLM_RECENT_DAYS": "45", "QUAL_FINBERT": "false",
                       "QUAL_CLOSE_CUTOFF_PKT": "13:00", "SIGNALS_MIN_CASES": "20", "SIGNALS_BOOTSTRAP_DRAWS": "2000",
                       "SIGNALS_LOOKBACK_DAYS": "90",
                       # Prompt 5 evidence bundles (D33)
                       "CONTEXT_BUDGET_TOKENS": "3500", "CONTEXT_CHARS_PER_TOKEN": "3.0", "BUNDLE_WINDOW_DAYS": "30", "PRICE_CONTEXT_DAYS": "20",
                       # Prompt 6 debate (D35) and the combined snapshot the API serves by default (D34)
                       "DEBATE_CONTEXT_BUDGET": "2200", "DEBATE_ROUNDS": "1", "DEBATE_MAX_OUTPUT_TOKENS": "4000", "SNAPSHOT_NAME": "psx-full-2026-11",
                       # Prompt 7 faithfulness layer (D36)
                       "FAITH_LEVEL": "L1", "FAITH_RETRY_THRESHOLD": "0.7", "FAITH_ABSTAIN_THRESHOLD": "0.4", "FAITH_CONSISTENCY_RUNS": "3",
                       "FAITH_FLIP_CONTROL": "true", "FAITH_FLIP_MOVE_CHANGE_PCT": "1.0",
                       # Prompt 7b (D37)
                       "CONTESTED_POLICY": "hold", "FAITH_TOKEN_BUDGET": "0",
                       # Prompt 8 portfolio builder (D38)
                       "MAX_DEBATES": "3", "BUY_CONFIDENCE_MIN": "0.6", "SELL_CONFIDENCE_MIN": "0.6", "LIQUIDITY_MAX_SHARE": "0.05",
                       "LOT_SIZE_PSX": "1", "TICK_SIZE_PKR": "0.01", "FEE_BROKER_PCT": "0.15", "FEE_BROKER_MIN_PER_SHARE_PKR": "0.03",
                       "FEE_SALES_TAX_ON_COMMISSION_PCT": "15.0", "FEE_EXCHANGE_CLEARING_PCT": "0.02", "FEE_CVT_PCT": "0.02",
                       "SIM_DRAWS": "10000", "SIM_BLOCK_DAYS": "5", "SIM_SEED": "20261114", "HISTORY_LOOKBACK_DAYS": "250",
                       "TARGET_UNLIKELY_SHARE": "0.3", "SUGGEST_STORED_ONLY": "false", "SUGGEST_ACCEPT_OLDER_TEMPLATES": "false",
                       # Mizan bridge (D40)
                       "EVIDENCE_SOURCE": "faithful", "DEBATE_QUESTION_RANKER": "plain", "MIZAN_PRICE_CACHE_TTL_S": "3600",
                       # advisor data (B1)
                       "SCORING_MIN_DAYS": "250",
                       # advisor scorecard (B2)
                       "ADVISOR_STABILITY_BAND_POINT": "0.5", "ADVISOR_CLUSTER_MIN_CORR": "0.3", "ADVISOR_CLUSTER_MIN_OVERLAP": "120",
                       "ADVISOR_LOW_VOLUME_FRACTION": "0.2", "ADVISOR_STALE_DAYS": "5", "ADVISOR_GAP_DAYS": "10",
                       # advisor filters and proxy cap (B2c, D46)
                       "ADVISOR_CLUSTER_MAX_SHARE": "0.2", "ADVISOR_CLUSTER_CAP_STEP": "0.01",
                       # advisor starter portfolio (B3a, D47)
                       "ADVISOR_STARTER_MAX_FEE_SHARE_PCT": "1.0", "ADVISOR_STARTER_MIN_POSITION_PKR": "25000", "ADVISOR_STARTER_MAX_PER_GROUP": "2",
                       "ADVISOR_STARTER_MIN_JOINT_DAYS": "120", "ADVISOR_STARTER_MAX_COV_CONDITION": "1000000",
                       "ADVISOR_STARTER_COMPOSITE_MIN": "0.4", "ADVISOR_STARTER_TRANCHES": "3", "ADVISOR_STARTER_TRANCHE_WEEKS": "2",
                       "ADVISOR_STARTER_TOPUP_MONTHS": "3", "ADVISOR_STARTER_SIM_DRAWS": "2000", "ADVISOR_STARTER_NOT_DEBATED_SHOWN": "10"}


def read_example() -> dict[str, str]:
    pairs = {}
    for line in ENV_EXAMPLE.read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.lstrip().startswith("#"):
            name, _, value = line.partition("=")
            pairs[name.strip()] = value.strip()
    return pairs


def test_defaults_are_safe():
    s = Settings(_env_file=None)
    assert s.llm_provider == "fake"
    assert s.live_fetch is False and s.fred_enabled is False and s.yfinance_enabled is False
    assert s.groq_api_key is None and s.anthropic_api_key is None
    assert "http://localhost:3000" in s.cors_origins


def test_env_file_path_is_absolute_backend_env():
    assert ENV_FILE.is_absolute()
    assert ENV_FILE.name == ".env" and ENV_FILE.parent.name == "backend"


def test_every_example_name_is_a_setting():
    fields = {name.upper() for name in Settings.model_fields}
    missing = set(read_example()) - fields
    assert not missing, f".env.example names without a Settings field: {missing}"


def test_example_has_no_values_except_safe_defaults():
    for name, value in read_example().items():
        assert value == NON_SECRET_DEFAULTS.get(name, ""), f"{name} in .env.example must be empty"


def test_secrets_are_not_shown_in_repr(tmp_path):
    env = tmp_path / ".env"
    env.write_text("GROQ_API_KEY=sk-test-123\n", encoding="utf-8")
    s = Settings(_env_file=env)
    assert s.groq_api_key.get_secret_value() == "sk-test-123"
    assert "sk-test-123" not in repr(s)


def test_faithfulness_thresholds_are_configurable():
    s = Settings(_env_file=None, faith_grounding_min=0.9, faith_consistency_runs=5)
    assert s.faith_grounding_min == 0.9 and s.faith_consistency_runs == 5
