"""FastAPI app for the Flutter UI. Run:  uvicorn api.main:app --host 0.0.0.0 --port 8000

Interactive docs at /docs, machine-readable contract at /openapi.json.
Every endpoint reads the verified snapshot or the local caches; none of them fetches from PSX (decision D11).
"""

import logging
import time
from datetime import date
from pathlib import Path

from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api import __version__
from api.config import Settings
from api.models import (AskContext, AskIn, AskOut, AskTimings, ClaimOut, Health, ModelTest, ModelTimings, SnapshotSummary,
                        TickerOut)
from mizan.data.evidence_db import DbPrices, EvidenceDbError
from mizan.data.prices import PriceRow, cached_price_rows
from mizan.data.tickers import TickerInfo, load_tickers
from mizan.fetcher.errors import CacheMiss
from mizan.llm import LLM, BadOutput, LLMUnavailable, ModelHealth, ModelMissing
from mizan.llm.ask import UngroundedAnswer, ask
from mizan.llm.ollama import OllamaClient
from mizan.llm.selftest import run_self_test
from mizan.retrieval.store import SnapshotError, SnapshotStore, resolve_snapshot_folder
from mizan.schemas import EvidenceBundle, EvidenceItem

LOCAL_ORIGINS = r"http://(localhost|127\.0\.0\.1)(:\d+)?"      # matched against the whole Origin header


def create_app(settings: Settings | None = None, llm: LLM | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    app = FastAPI(
        title="Mizan retrieval API",
        version=__version__,
        description="Evidence bundles for PSX tickers, as of a date. Serves a frozen snapshot; never fetches live.",
    )
    app.state.settings = settings
    # For a Flutter web build served from this machine (a desktop build is not subject to CORS). Extra origins, such as a web
    # build on another machine, come from MIZAN_CORS_ORIGINS.
    app.add_middleware(CORSMiddleware, allow_origin_regex=LOCAL_ORIGINS, allow_origins=list(settings.cors_origins),
                       allow_methods=["GET", "POST"], allow_headers=["Content-Type"])
    # no request is made until a /model/... endpoint is called
    app.state.llm = llm or OllamaClient(settings.ollama_url, settings.ollama_model, chat_timeout_s=settings.ollama_timeout_s,
                                        num_ctx=settings.ollama_num_ctx, num_predict=settings.ollama_num_predict,
                                        seed=settings.ollama_seed,
                                        keep_alive=settings.ollama_keep_alive)

    # Both are loaded once at startup. A failure does not stop the server: /health reports it and the endpoints that
    # need the data answer 503 with the reason, so the UI can show it.
    app.state.store, app.state.snapshot_error = None, None
    app.state.evidence_source, db_error, log = "files", None, logging.getLogger("uvicorn.error")
    if settings.evidence_source == "database":
        # optional (D23): read the snapshot from the central Postgres; on any failure fall back to the jsonl files
        try:
            if not settings.database_url:
                raise SnapshotError("MIZAN_DATABASE_URL is not set")
            app.state.store = SnapshotStore.from_database(Path(settings.snapshot).name, settings.database_url)
        except SnapshotError as exc:
            db_error = str(exc)
            log.warning("evidence database not used, falling back to the snapshot files: %s", exc)
        else:
            app.state.evidence_source = "database"
            log.warning("evidence snapshot '%s' read from the database (%d items)", app.state.store.name, len(app.state.store.items))
    if app.state.store is None:
        try:
            app.state.store = SnapshotStore.load(resolve_snapshot_folder(settings.snapshot, settings.snapshots_dir))
        except SnapshotError as exc:
            app.state.snapshot_error = f"database: {db_error}; files: {exc}" if db_error else str(exc)
    try:
        app.state.tickers = {t.ticker: t for t in load_tickers(settings.ticker_names_path)}
        app.state.tickers_error = None
    except (OSError, ValueError) as exc:
        app.state.tickers, app.state.tickers_error = {}, f"ticker list not usable: {exc}"

    # Prices from the database are cached in memory (D23). Warm every configured ticker now; a failure only means a slower first request.
    app.state.db_prices = None
    if settings.evidence_source == "database":
        app.state.db_prices = DbPrices(settings.database_url, settings.price_cache_ttl_s)
        if app.state.tickers:
            try:
                log.warning("price cache warmed for %d tickers", app.state.db_prices.warm(app.state.tickers))
            except EvidenceDbError as exc:
                log.warning("price cache not warmed, continuing: %s", exc)

    # --- shared dependencies ----------------------------------------------------------
    def get_store(request: Request) -> SnapshotStore:
        if request.app.state.store is None:
            raise HTTPException(503, f"Evidence snapshot is not usable: {request.app.state.snapshot_error}")
        return request.app.state.store

    def get_tickers(request: Request) -> dict[str, TickerInfo]:
        if request.app.state.tickers_error:
            raise HTTPException(503, request.app.state.tickers_error)
        return request.app.state.tickers

    def known_ticker(ticker: str, tickers: dict[str, TickerInfo] = Depends(get_tickers)) -> str:
        symbol = ticker.strip().upper()
        if symbol not in tickers:
            raise HTTPException(404, f"Unknown ticker '{ticker}'. Known tickers: {', '.join(sorted(tickers))}.")
        return symbol

    # Readable 422s: one sentence the UI can show instead of FastAPI's list of error objects.
    @app.exception_handler(RequestValidationError)
    async def readable_validation_error(request: Request, exc: RequestValidationError):
        parts = [f"{' '.join(str(p) for p in e['loc'][1:]) or e['loc'][0]}: {e['msg']}" for e in exc.errors()]
        hint = " Dates must look like YYYY-MM-DD." if any(e["type"].startswith("date") for e in exc.errors()) else ""
        return JSONResponse(status_code=422, content={"detail": "Invalid request: " + "; ".join(parts) + "." + hint})

    # --- 1. health ----------------------------------------------------------------------
    @app.get("/health", response_model=Health, tags=["status"])
    def health(request: Request) -> Health:
        state = request.app.state
        degraded = state.store is None or state.tickers_error is not None
        return Health(
            status="degraded" if degraded else "ok",
            app_version=__version__,
            live_fetching_enabled=settings.live_fetching_enabled,
            snapshot=SnapshotSummary(**state.store.summary()) if state.store else None,
            snapshot_error=state.snapshot_error,
            evidence_source=state.evidence_source,
            tickers_error=state.tickers_error,
        )

    # --- 2. tickers ---------------------------------------------------------------------
    @app.get("/tickers", response_model=list[TickerOut], tags=["evidence"])
    def tickers(request: Request, configured: dict[str, TickerInfo] = Depends(get_tickers)) -> list[TickerOut]:
        store = request.app.state.store
        out = []
        for info in configured.values():
            count = store.item_count_for(info.ticker) if store else None
            out.append(TickerOut(ticker=info.ticker, company_name=info.company_name, names=list(info.names),
                                 items_in_snapshot=count, has_data=bool(count)))
        return out

    # --- 3. bundle ----------------------------------------------------------------------
    @app.get("/tickers/{ticker}/bundle", response_model=EvidenceBundle, tags=["evidence"])
    def bundle(
        ticker: str = Depends(known_ticker),
        as_of: date | None = Query(None, description="YYYY-MM-DD. Items dated after it are excluded. Default: the newest date in the snapshot."),
        store: SnapshotStore = Depends(get_store),
    ) -> EvidenceBundle:
        """The ticker's evidence dated on or before `as_of` (plus MACRO items). A known ticker with no data gives an empty list."""
        return store.bundle(ticker, as_of or store.latest_date() or date.today())

    # --- 4. one evidence item -----------------------------------------------------------
    @app.get("/evidence/{item_id}", response_model=EvidenceItem, tags=["evidence"])
    def evidence(
        item_id: str,
        as_of: date | None = Query(None, description="YYYY-MM-DD. An item dated after it is treated as not found."),
        store: SnapshotStore = Depends(get_store),
    ) -> EvidenceItem:
        item = store.get(item_id, as_of)
        if item is None:
            visible = f" visible as of {as_of}" if as_of else ""
            raise HTTPException(404, f"No evidence item '{item_id}'{visible} in snapshot '{store.name}'.")
        return item

    # --- 5. cached prices -----------------------------------------------------------------
    @app.get("/tickers/{ticker}/prices", response_model=list[PriceRow], tags=["evidence"])
    def prices(
        ticker: str = Depends(known_ticker),
        start: date | None = Query(None, description="YYYY-MM-DD. Default: 90 days before `end`."),
        end: date | None = Query(None, description="YYYY-MM-DD. Default: the newest cached date."),
        as_of: date | None = Query(None, description="YYYY-MM-DD. Caps `end`: later prices are never returned."),
    ) -> list[PriceRow]:
        """Daily OHLCV rows, oldest first: from evidence.prices when MIZAN_EVIDENCE_SOURCE=database, else the local price cache."""
        from_db = settings.evidence_source == "database"
        try:
            if from_db:
                return app.state.db_prices.rows(ticker, start, end, as_of)
            return cached_price_rows(settings.cache_dir, ticker, start, end, as_of)
        except EvidenceDbError as exc:
            raise HTTPException(503, f"Prices for {ticker} are not available from the database: {exc}")
        except CacheMiss:
            if from_db:
                raise HTTPException(503, f"Prices for {ticker} are not in the database (scripts/load_prices_to_db.py loads them).")
            raise HTTPException(503, f"Prices for {ticker} are not cached on this machine, and the API never fetches live. "
                                     f"Fetch them once with the snapshot builder (python -m mizan.data.build_snapshot ... --live), then retry.")
        except ValueError as exc:
            raise HTTPException(422, f"Invalid request: {exc}.")

    # --- 6. model health --------------------------------------------------------------------
    @app.get("/model/health", response_model=ModelHealth, tags=["model"])
    def model_health(request: Request) -> ModelHealth:
        """Whether the Ollama server answers, the configured model is pulled and loaded, its quantization and its VRAM use."""
        try:
            return request.app.state.llm.health()
        except LLMUnavailable as exc:
            raise HTTPException(503, str(exc))

    # --- 7. one structured model response -----------------------------------------------------
    @app.post("/model/test", response_model=ModelTest, tags=["model"])
    def model_test(request: Request) -> ModelTest:
        """Sends one fixed small prompt and returns the model's schema-checked JSON reply with its timings.
        503: server unreachable or model not pulled. 502: no schema-valid reply after one retry."""
        try:
            result = run_self_test(request.app.state.llm)
        except (ModelMissing, LLMUnavailable) as exc:
            raise HTTPException(503, str(exc))
        except BadOutput as exc:
            raise HTTPException(502, str(exc))
        return ModelTest(model=result.model, parsed=result.parsed, text=result.text,
                         timings_ms=ModelTimings(total=result.total_ms, load=result.load_ms),
                         tokens_per_second=result.tokens_per_second, prompt_tokens=result.prompt_tokens,
                         completion_tokens=result.completion_tokens)

    # --- 8. answer a question over the as-of evidence --------------------------------------------
    @app.post("/ask", response_model=AskOut, tags=["model"])
    def ask_question(body: AskIn, request: Request, tickers: dict[str, TickerInfo] = Depends(get_tickers)) -> AskOut:
        """Answers `question` from the ticker's evidence dated on or before `as_of` (plus MACRO), cut to the token budget.
        Every claim cites evidence ids, and every cited id is one of the items returned in `evidence`.
        404: unknown ticker. 422: bad input. 503: snapshot not usable, model server unreachable or model not pulled.
        502: the model's reply did not match the schema, or cited evidence it was not shown, after one retry."""
        ticker = known_ticker(body.ticker, tickers)
        store = get_store(request)
        as_of = body.as_of or store.latest_date() or date.today()
        started = time.perf_counter()
        evidence = store.bundle(ticker, as_of)
        bundle_ms = (time.perf_counter() - started) * 1000
        try:
            result = ask(body.question, evidence, request.app.state.llm, settings.ask_budget_tokens)
        except (ModelMissing, LLMUnavailable) as exc:
            raise HTTPException(503, str(exc))
        except (BadOutput, UngroundedAnswer) as exc:
            raise HTTPException(502, str(exc))
        return AskOut(
            ticker=ticker, as_of=as_of, answer=result.answer,
            claims=[ClaimOut(text=c.text, evidence_ids=list(c.evidence_ids)) for c in result.claims],
            evidence=list(result.evidence), cited_ids=list(result.cited_ids),
            insufficient_evidence=result.insufficient_evidence, model=result.model,
            timings_ms=AskTimings(retrieval=round(bundle_ms + result.timings.retrieval_ms, 1), model=result.timings.model_ms),
            tokens_per_second=result.tokens_per_second, prompt_tokens=result.prompt_tokens,
            completion_tokens=result.completion_tokens,
            context=AskContext(budget_tokens=result.context.budget_tokens, used_tokens=result.context.used_tokens,
                               dropped=result.context.dropped),
            attempts=result.attempts)

    return app


app = create_app()
