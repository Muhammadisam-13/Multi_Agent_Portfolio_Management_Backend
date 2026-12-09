"""FastAPI app. Run from backend/:  uvicorn app.main:app --reload --port 8000"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api import advisor, debate, evidence, health, model, portfolio, qual, quant, search, signals
from app.core.config import Settings, get_settings


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s = app.dependency_overrides.get(get_settings, lambda: settings)()
        evidence.warm_evidence_store(app, s)
        advisor.start_warm(app, s)            # D49: in a background thread; a failure is logged and the API starts anyway
        yield

    app = FastAPI(title="FaithfulTrader API", version=__version__, lifespan=lifespan,
                  description="Decision support and paper trading for PSX stocks. Not financial advice.")
    app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=False,
                       allow_methods=["GET", "POST", "PUT", "DELETE"], allow_headers=["*"])
    app.state.model_health_cache = model.HealthCache()
    app.state.snapshot_cache = {}
    app.state.evidence_cache = {}
    app.include_router(health.router)
    app.include_router(model.router)
    app.include_router(quant.router)
    app.include_router(qual.router)
    app.include_router(signals.router)
    app.include_router(evidence.router)
    app.include_router(debate.router)
    app.include_router(portfolio.router)
    app.include_router(search.router)
    app.include_router(advisor.router)
    return app


app = create_app()
