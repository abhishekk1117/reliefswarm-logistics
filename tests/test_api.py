"""Integration tests for FastAPI endpoints, validation bounds, session isolation, and security headers."""

from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app, mutation_limiter

client = TestClient(app)


def _headers(session_id: str = "test-session-main") -> dict[str, str]:
    return {"X-Session-ID": session_id}


def test_health_and_ui_security_headers() -> None:
    health = client.get("/health")
    assert health.status_code == 200
    body = health.json()
    assert body["status"] == "healthy"
    assert body["agents"] == 4
    assert "llm_mode" in body
    assert "active_sessions" in body

    index = client.get("/")
    assert index.status_code == 200
    assert "RELIEFSWARM" in index.text
    assert "cdn.tailwindcss.com" not in index.text
    assert index.headers.get("x-content-type-options") == "nosniff"
    assert index.headers.get("x-frame-options") == "DENY"
    assert index.headers.get("cross-origin-opener-policy") == "same-origin-allow-popups"
    assert index.headers.get("cross-origin-resource-policy") == "same-origin"
    csp = index.headers.get("content-security-policy", "")
    assert "style-src-elem 'self'" in csp
    assert "script-src 'self' https://unpkg.com" in csp


def test_session_isolation_between_concurrent_users() -> None:
    h_a = _headers("judge-alpha-01")
    h_b = _headers("judge-beta-02")

    client.post("/api/simulate/event", json={"event_type": "reset"}, headers=h_a)
    client.post("/api/simulate/event", json={"event_type": "reset"}, headers=h_b)

    # Judge A triggers Category-4 Cyclone; Judge B's session must stay untouched
    cyc_a = client.post("/api/simulate/event", json={"event_type": "cyclone"}, headers=h_a).json()
    state_b = client.get("/api/state", headers=h_b).json()

    assert any(s["id"] == "CYCLONE-VORTEX-4" for s in cyc_a["storms"])
    assert not any(s["id"] == "CYCLONE-VORTEX-4" for s in state_b["storms"])


def test_state_step_and_chaos_lifecycle() -> None:
    h = _headers("lifecycle-sess")
    reset_res = client.post("/api/simulate/event", json={"event_type": "reset"}, headers=h)
    assert reset_res.status_code == 200
    initial = reset_res.json()
    assert len(initial["warehouses"]) == 4
    assert len(initial["zones"]) == 6
    assert len(initial["vehicles"]) == 6

    stepped = client.post("/api/swarm/step", headers=h).json()
    assert stepped["tick"] == initial["tick"] + 1

    cyclone = client.post("/api/simulate/event", json={"event_type": "cyclone"}, headers=h).json()
    assert any(s["id"] == "CYCLONE-VORTEX-4" for s in cyclone["storms"])
    assert any(c["status"] == "BLOCKED" for c in cyclone["corridors"])

    sos = client.post("/api/simulate/event", json={"event_type": "hospital_sos"}, headers=h).json()
    nola = next(z for z in sos["zones"] if z["id"] == "ZONE-NOLA")
    assert nola["urgency"] == "CRITICAL"

    assert client.post("/api/simulate/event", json={"event_type": "sos"}, headers=h).status_code == 200
    assert client.post("/api/simulate/event", json={"event_type": "breakdown"}, headers=h).status_code == 200
    assert client.post("/api/simulate/event", json={"event_type": "live_weather"}, headers=h).status_code == 200


def test_manual_dispatch_and_validation_boundaries() -> None:
    h = _headers("validation-sess")
    client.post("/api/simulate/event", json={"event_type": "reset"}, headers=h)

    ok = client.post(
        "/api/dispatch/manual",
        json={"zone_id": "ZONE-GAL", "supply_type": "clean_water", "quantity": 120, "priority": "HIGH"},
        headers=h,
    )
    assert ok.status_code == 200

    # Quantity below minimum (10) -> 422
    too_low = client.post(
        "/api/dispatch/manual",
        json={"zone_id": "ZONE-GAL", "supply_type": "clean_water", "quantity": 5, "priority": "HIGH"},
        headers=h,
    )
    assert too_low.status_code == 422

    # Quantity above maximum (2000) -> 422
    too_high = client.post(
        "/api/dispatch/manual",
        json={"zone_id": "ZONE-GAL", "supply_type": "clean_water", "quantity": 9999, "priority": "HIGH"},
        headers=h,
    )
    assert too_high.status_code == 422

    # Unknown zone -> 404
    bad_zone = client.post(
        "/api/dispatch/manual",
        json={"zone_id": "UNKNOWN-ZONE", "supply_type": "clean_water", "quantity": 50, "priority": "HIGH"},
        headers=h,
    )
    assert bad_zone.status_code == 404


def test_inventory_clamping_and_faulted_vehicle_rejection() -> None:
    h = _headers("clamping-sess")
    client.post("/api/simulate/event", json={"event_type": "reset"}, headers=h)

    # Clamp to 0 floor
    zeroed = client.post(
        "/api/inventory/adjust",
        json={"warehouse_id": "WH-HOU", "supply_type": "medical_kits", "delta": -5000},
        headers=h,
    )
    assert zeroed.status_code == 200
    hou = next(w for w in zeroed.json()["warehouses"] if w["id"] == "WH-HOU")
    assert hou["inventory"]["medical_kits"] == 0

    # Clamp to max_capacity ceiling
    maxed = client.post(
        "/api/inventory/adjust",
        json={"warehouse_id": "WH-HOU", "supply_type": "medical_kits", "delta": 5000},
        headers=h,
    )
    hou_max = next(w for w in maxed.json()["warehouses"] if w["id"] == "WH-HOU")
    assert hou_max["inventory"]["medical_kits"] == hou_max["max_capacity"]["medical_kits"]

    # Breakdown TRUCK-01 then reject manual dispatch targeting TRUCK-01
    client.post(
        "/api/simulate/event",
        json={"event_type": "fleet_breakdown", "target_id": "TRUCK-01"},
        headers=h,
    )
    rejected = client.post(
        "/api/dispatch/manual",
        json={
            "zone_id": "ZONE-GAL",
            "supply_type": "clean_water",
            "quantity": 100,
            "priority": "HIGH",
            "vehicle_id": "TRUCK-01",
        },
        headers=h,
    )
    assert rejected.status_code == 400


def test_rate_limiter_enforces_429_when_exhausted() -> None:
    mutation_limiter._buckets.clear()
    original_max = mutation_limiter.max_requests
    mutation_limiter.max_requests = 3
    try:
        h = _headers("ratelimit-sess")
        assert client.post("/api/swarm/step", headers=h).status_code == 200
        assert client.post("/api/swarm/step", headers=h).status_code == 200
        assert client.post("/api/swarm/step", headers=h).status_code == 200
        blocked = client.post("/api/swarm/step", headers=h)
        assert blocked.status_code == 429
    finally:
        mutation_limiter.max_requests = original_max
        mutation_limiter._buckets.clear()
