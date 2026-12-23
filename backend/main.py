"""FastAPI application entrypoint for WLED Calendar."""

from __future__ import annotations

import hmac
import logging
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from backend.config import settings
from backend.db import init_db
from backend.routers import controller, effects, feeds, google_oauth, schedule
from backend.scheduler import start_scheduler, stop_scheduler
from backend.wled_client import sync_controller_profile

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Initialize SQLite, sync WLED controller profile if reachable, and run scheduler."""
    init_db()
    try:
        await sync_controller_profile()
    except Exception as exc:
        logger.warning("WLED controller not reachable on startup: %s", exc)
    start_scheduler()
    try:
        yield
    finally:
        stop_scheduler()


app = FastAPI(title="WLED Calendar", version="0.1.0", lifespan=lifespan)

allowed_origins = [origin.strip() for origin in settings.cors_origins.split(",") if origin.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", "X-API-Key"],
)


@app.middleware("http")
async def api_token_middleware(request: Request, call_next):
    """Enforce optional bearer/API-key auth on /api routes when settings.api_token is set."""
    token = settings.api_token.strip()
    path = request.url.path
    if token and request.method != "OPTIONS" and path.startswith("/api/") and path not in {"/api/health", "/api/google/callback"}:
        auth_header = request.headers.get("authorization", "")
        bearer = auth_header[7:].strip() if auth_header.lower().startswith("bearer ") else ""
        api_key = request.headers.get("x-api-key", "").strip()
        provided = bearer or api_key
        if not provided or not hmac.compare_digest(provided, token):
            return JSONResponse(status_code=401, content={"detail": "Unauthorized"})
    return await call_next(request)

app.include_router(controller.router)
app.include_router(effects.router)
app.include_router(schedule.router)
app.include_router(feeds.router)
app.include_router(google_oauth.router)


@app.get("/api/health")
def health() -> dict[str, str]:
    """Simple healthcheck endpoint."""
    return {"status": "ok"}


FRONTEND_DIST = Path(__file__).resolve().parent.parent / "frontend" / "dist"
if FRONTEND_DIST.exists():
    dist_root = FRONTEND_DIST.resolve()
    assets_dir = dist_root / "assets"
    if assets_dir.exists():
        app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

    @app.get("/{full_path:path}")
    def serve_spa(full_path: str) -> FileResponse:
        """Serve built React SPA for all non-API routes."""
        if full_path:
            candidate = (dist_root / full_path).resolve()
            if candidate.is_relative_to(dist_root) and candidate.is_file():
                return FileResponse(candidate)
        return FileResponse(dist_root / "index.html")
