"""FastAPI entrypoint serving the ReliefSwarm Command Center API & UI."""

from __future__ import annotations

import time
from pathlib import Path

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.models import (
    InventoryAdjustRequest,
    ManualDispatchRequest,
    SimulateEventRequest,
    WorldState,
)
from app.session_store import SessionStore, SlidingWindowRateLimiter
from app.state import SimulationEngine

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"

settings = get_settings()
session_store = SessionStore(settings=settings)
mutation_limiter = SlidingWindowRateLimiter(max_requests=40, window_seconds=10.0)
server_started_at = time.monotonic()

app = FastAPI(
    title=settings.app_title,
    version=settings.app_version,
    docs_url="/api/docs",
    redoc_url="/api/redoc",
)


def get_session_engine(
    x_session_id: str | None = Header(default=None, alias="X-Session-ID"),
) -> SimulationEngine:
    """Resolve isolated SimulationEngine for the requesting browser session."""
    return session_store.get(x_session_id)


def enforce_rate_limit(request: Request) -> None:
    """Protect mutating and AI-backed endpoints against burst abuse."""
    client_ip = request.client.host if request.client else "unknown"
    if not mutation_limiter.allow(client_ip):
        raise HTTPException(status_code=429, detail="Rate limit exceeded; slow down requests.")


@app.middleware("http")
async def add_security_headers(request: Request, call_next) -> Response:
    """Attach strict defensive HTTP security headers."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), geolocation=(), microphone=()"
    response.headers["Cross-Origin-Opener-Policy"] = "same-origin-allow-popups"
    response.headers["Cross-Origin-Resource-Policy"] = "same-origin"
    if request.url.scheme == "https":
        response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; "
        "script-src 'self' https://unpkg.com; "
        "style-src 'self' https://unpkg.com https://fonts.googleapis.com; "
        "style-src-elem 'self' https://unpkg.com https://fonts.googleapis.com; "
        "style-src-attr 'unsafe-inline'; "
        "font-src 'self' https://fonts.gstatic.com; "
        "img-src 'self' data: https://*.basemaps.cartocdn.com https://server.arcgisonline.com https://*.tile.openstreetmap.org https://unpkg.com; "
        "connect-src 'self'; "
        "object-src 'none'; "
        "base-uri 'none'; "
        "frame-ancestors 'none'"
    )
    return response


@app.get("/", include_in_schema=False)
async def serve_index() -> FileResponse:
    """Serve the Command Center single-page application."""
    index_path = STATIC_DIR / "index.html"
    if not index_path.exists():
        raise HTTPException(status_code=404, detail="Frontend index.html not found")
    return FileResponse(index_path)


@app.get("/health")
async def health_check() -> dict[str, object]:
    """Cloud Run readiness and liveness probe endpoint."""
    default_engine = session_store.get("default")
    return {
        "status": "healthy",
        "agents": 4,
        "uptime_s": round(time.monotonic() - server_started_at, 2),
        "llm_mode": default_engine.coordinator.llm_mode,
        "active_sessions": session_store.active_count(),
    }


@app.get("/api/state", response_model=WorldState)
async def get_world_state(
    engine: SimulationEngine = Depends(get_session_engine),
) -> WorldState:
    """Return the complete live telemetry snapshot for the caller's session."""
    return engine.snapshot()


@app.post("/api/swarm/step", response_model=WorldState)
async def step_swarm(
    _: None = Depends(enforce_rate_limit),
    engine: SimulationEngine = Depends(get_session_engine),
) -> WorldState:
    """Advance the multi-agent simulation by one autonomous consensus tick."""
    return engine.step()


@app.post("/api/simulate/event", response_model=WorldState)
async def simulate_event(
    payload: SimulateEventRequest,
    _: None = Depends(enforce_rate_limit),
    engine: SimulationEngine = Depends(get_session_engine),
) -> WorldState:
    """Trigger a disaster chaos scenario (cyclone, hospital_sos, fleet_breakdown, reset)."""
    return await engine.simulate_event(payload)


@app.post("/api/simulate/live-weather", response_model=WorldState)
async def sync_live_weather(
    _: None = Depends(enforce_rate_limit),
    engine: SimulationEngine = Depends(get_session_engine),
) -> WorldState:
    """Sync live Gulf Coast wind & precipitation from Open-Meteo into WeatherGuard-AI."""
    return await engine.sync_live_weather()


@app.post("/api/dispatch/manual", response_model=WorldState)
async def manual_dispatch(
    payload: ManualDispatchRequest,
    _: None = Depends(enforce_rate_limit),
    engine: SimulationEngine = Depends(get_session_engine),
) -> WorldState:
    """Execute a manual emergency dispatch through StockPulse-AI and PathFinder-AI."""
    try:
        return engine.manual_dispatch(payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/inventory/adjust", response_model=WorldState)
async def adjust_inventory(
    payload: InventoryAdjustRequest,
    _: None = Depends(enforce_rate_limit),
    engine: SimulationEngine = Depends(get_session_engine),
) -> WorldState:
    """Adjust regional warehouse inventory levels (restock or inject shortage)."""
    try:
        return engine.adjust_inventory(payload)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")
