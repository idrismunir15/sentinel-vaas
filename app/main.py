"""FastAPI application entrypoint for Sentinel VAAS."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.routes import router
from app.core.config import Settings, settings as default_settings
from app.engine.pipeline import AnalyticsService
from app.storage.database import Database

STATIC_DIR = Path(__file__).parent / "static"


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    cfg = custom_settings or default_settings

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        db = Database(cfg.database_path)
        if cfg.auto_seed_demo:
            db.seed_demo_cameras()
        service = AnalyticsService(cfg, db)
        app.state.db = db
        app.state.service = service
        try:
            yield
        finally:
            await service.shutdown()
            db.close()

    app = FastAPI(
        title=cfg.app_name,
        version=cfg.app_version,
        description=(
            "Proactive & Predictive Visual Analytics as a Service (VAAS) for CCTV cameras. "
            "Tracks moving objects, predicts zone breaches before intrusion, scores behavioral risk, "
            "and triggers real-time WebSocket and webhook responses."
        ),
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(router)

    if STATIC_DIR.exists():
        app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/health", tags=["system"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "service": cfg.app_name, "version": cfg.app_version}

    @app.get("/", include_in_schema=False)
    async def dashboard() -> FileResponse:
        return FileResponse(STATIC_DIR / "index.html")

    return app


app = create_app()
