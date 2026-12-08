"""Tests for Gemini structured StrategicDirective, unreachable-corridor rollback, and live weather sync."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from fastapi.testclient import TestClient

from app.agents import PathFinderAgent, StockPulseAgent, SwarmCommandAgent, WeatherGuardAgent
from app.config import Settings
from app.main import app
from app.models import ManualDispatchRequest, StrategicDirective
from app.session_store import SessionStore
from app.state import SimulationEngine

client = TestClient(app)


def test_gemini_structured_directive_integration_with_mock_client() -> None:
    settings = Settings(gemini_api_key=None)
    coordinator = SwarmCommandAgent(
        settings,
        WeatherGuardAgent(),
        StockPulseAgent(),
        PathFinderAgent(),
    )

    mock_directive = StrategicDirective(
        strategy_code="NORTHERN_BYPASS_REROUTE",
        priority_order="CRITICAL",
        rationale="Mocked Gemini verified US-59/I-49 bypass is flood-free.",
        risk_tradeoff="Adds 140 km distance in exchange for zero flood risk.",
        confidence=0.97,
    )

    class _FakeModels:
        def generate_content(self, **kwargs):
            assert kwargs["config"].response_schema is StrategicDirective
            return SimpleNamespace(parsed=mock_directive, text="")

    coordinator._genai_client = SimpleNamespace(models=_FakeModels())
    coordinator.llm_mode = "gemini-live"

    fallback = StrategicDirective(
        strategy_code="NOMINAL_SWARM_MONITORING",
        priority_order="NORMAL",
        rationale="Fallback",
        risk_tradeoff="None",
        confidence=0.5,
    )
    result = asyncio.run(coordinator.synthesize_directive("Test prompt", fallback))
    assert result.strategy_code == "NORTHERN_BYPASS_REROUTE"
    assert result.confidence == 0.97


def test_gemini_fallback_when_client_raises() -> None:
    settings = Settings(gemini_api_key=None)
    coordinator = SwarmCommandAgent(
        settings,
        WeatherGuardAgent(),
        StockPulseAgent(),
        PathFinderAgent(),
    )

    class _FailingModels:
        def generate_content(self, **kwargs):
            raise RuntimeError("Simulated Gemini outage")

    coordinator._genai_client = SimpleNamespace(models=_FailingModels())
    fallback = StrategicDirective(
        strategy_code="CARGO_RESCUE_HANDOFF",
        priority_order="CRITICAL",
        rationale="Deterministic fallback active.",
        risk_tradeoff="Reserve unit committed.",
        confidence=0.91,
    )
    result = asyncio.run(coordinator.synthesize_directive("Test prompt", fallback))
    assert result.strategy_code == "CARGO_RESCUE_HANDOFF"
    assert result.rationale == "Deterministic fallback active."


def test_unreachable_corridor_rolls_back_inventory() -> None:
    engine = SimulationEngine(session_id="rollback-test")
    # Block every corridor connected to ZONE-GAL
    for c in engine.corridors:
        if c.from_node == "ZONE-GAL" or c.to_node == "ZONE-GAL":
            c.status = "BLOCKED"

    hou = next(w for w in engine.warehouses if w.id == "WH-HOU")
    initial_water = hou.inventory.clean_water

    try:
        engine.manual_dispatch(
            ManualDispatchRequest(
                zone_id="ZONE-GAL",
                supply_type="clean_water",
                quantity=100,
                priority="HIGH",
                vehicle_id="TRUCK-04",
            )
        )
        raise AssertionError("Expected ValueError for unreachable zone")
    except ValueError as exc:
        assert "weather-blocked" in str(exc)

    # Inventory must be restored after failed route lookup
    assert hou.inventory.clean_water == initial_water


def test_session_store_lru_eviction_and_sanitization() -> None:
    store = SessionStore(settings=Settings(), max_sessions=2, ttl_seconds=3600.0)
    assert SessionStore.sanitize_session_id("invalid id with spaces!") == "default"

    store.get("sess-1")
    store.get("sess-2")
    store.get("sess-3")  # Evicts sess-1
    assert store.active_count() == 2


def test_live_weather_sync_endpoint_handles_offline_or_live_gracefully() -> None:
    resp = client.post("/api/simulate/live-weather", headers={"X-Session-ID": "meteo-sess"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["weather_source"] in ("SIMULATED", "LIVE_OPEN_METEO")
    assert len(data["storms"]) >= 1
