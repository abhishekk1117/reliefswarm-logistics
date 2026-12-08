"""Unit tests for the 4 autonomous AI agents, geometry math, burn rates, and two-stage routing."""

from __future__ import annotations

import asyncio

from app.agents import (
    PathFinderAgent,
    StockPulseAgent,
    SwarmCommandAgent,
    WeatherGuardAgent,
)
from app.agents.weather_agent import haversine_km, point_to_segment_km
from app.config import Settings
from app.simulation_data import (
    build_initial_corridors,
    build_initial_nodes,
    build_initial_storms,
    build_initial_vehicles,
    build_initial_warehouses,
    build_initial_zones,
)


def test_geometry_haversine_and_segment_distance() -> None:
    # Houston to Beaumont is roughly 120-135 km great-circle
    dist = haversine_km(29.7604, -95.3698, 30.0802, -94.1266)
    assert 115.0 < dist < 140.0

    # Point directly on midpoint of segment should have ~0 km distance
    seg_d = point_to_segment_km(30.0, -93.0, 30.0, -94.0, 30.0, -92.0)
    assert seg_d < 0.2


def test_weather_agent_blocks_central_corridor_on_cat4_cyclone() -> None:
    weather = WeatherGuardAgent(block_threshold=0.70, caution_threshold=0.35)
    corridors = build_initial_corridors()
    storms = build_initial_storms()

    cyclone = weather.spawn_category4_cyclone(storms)
    assert cyclone.severity == "EXTREME"

    report = weather.evaluate_corridors(corridors, storms)
    blocked_ids = {b["corridor_id"] for b in report["blocked_corridors"]}

    assert "COR-LCH-LFT" in blocked_ids
    assert "COR-LFT-BTR" in blocked_ids
    assert "COR-SHV-ALX" not in blocked_ids
    assert "COR-ALX-BTR" not in blocked_ids


def test_inventory_agent_executes_multi_hub_split_allocation() -> None:
    stock_agent = StockPulseAgent()
    warehouses = build_initial_warehouses()
    zones = build_initial_zones()
    nola = next(z for z in zones if z.id == "ZONE-NOLA")

    plan = stock_agent.allocate_supplies(warehouses, nola, "medical_kits", 1400)

    assert plan["allocated_units"] == 1400
    assert plan["shortfall_units"] == 0
    assert plan["is_split_allocation"] is True
    assert len(plan["allocations"]) >= 2


def test_burn_tick_uses_zone_burn_rate_and_updates_depletion_runway() -> None:
    stock_agent = StockPulseAgent()
    zones = build_initial_zones()
    nola = next(z for z in zones if z.id == "ZONE-NOLA")
    before_water = nola.needs.clean_water

    stock_agent.apply_burn_tick(zones)

    assert nola.needs.clean_water > before_water
    assert 0.5 <= nola.hours_to_depletion <= 24.0


def test_routing_agent_reroutes_around_blocked_central_corridor() -> None:
    weather = WeatherGuardAgent()
    routing = PathFinderAgent()
    nodes = {n.id: n for n in build_initial_nodes()}
    corridors = build_initial_corridors()
    storms = build_initial_storms()
    vehicles = build_initial_vehicles()

    weather.spawn_category4_cyclone(storms)
    weather.evaluate_corridors(corridors, storms)

    reroutes = routing.reroute_impacted_vehicles(vehicles, nodes, corridors, storms)
    rerouted_ids = {r["vehicle_id"] for r in reroutes}

    assert "TRUCK-01" in rerouted_ids
    truck_01 = next(v for v in vehicles if v.id == "TRUCK-01")
    assert truck_01.status == "REROUTED"
    assert truck_01.route_mode == "REROUTED"
    assert any(n in truck_01.route_nodes for n in ("JCT-LFK", "WH-SHV", "JCT-ALX"))


def test_routing_agent_two_stage_pickup_avoids_teleporting() -> None:
    routing = PathFinderAgent()
    nodes = {n.id: n for n in build_initial_nodes()}
    corridors = build_initial_corridors()
    storms = build_initial_storms()
    zones = {z.id: z for z in build_initial_zones()}
    vehicles = build_initial_vehicles()

    # DRONE-02 is idle at Baton Rouge (WH-BTR); assign pickup at Houston (WH-HOU) -> Galveston
    drone = next(v for v in vehicles if v.id == "DRONE-02")
    orig_lat, orig_lon = drone.lat, drone.lon
    leg2 = routing.find_safe_route("WH-HOU", "ZONE-GAL", nodes, corridors, vehicle_type="DRONE", storms=storms)

    routing.assign_mission(
        drone,
        "WH-HOU",
        zones["ZONE-GAL"],
        "clean_water",
        100,
        leg2,
        nodes=nodes,
        corridors=corridors,
        storms=storms,
    )

    assert drone.status == "TRANSIT_TO_HUB"
    assert drone.pickup_hub_id == "WH-HOU"
    assert drone.pending_units == 100
    assert drone.cargo_units == 0
    # Coordinates must remain at Baton Rouge instead of teleporting to Houston
    assert abs(drone.lat - orig_lat) < 0.01 and abs(drone.lon - orig_lon) < 0.01


def test_coordinator_agent_reassigns_faulted_vehicle_cargo() -> None:
    settings = Settings(gemini_api_key=None)
    weather = WeatherGuardAgent()
    stock = StockPulseAgent()
    routing = PathFinderAgent()
    coordinator = SwarmCommandAgent(settings, weather, stock, routing)

    nodes = {n.id: n for n in build_initial_nodes()}
    zones = build_initial_zones()
    zones_map = {z.id: z for z in zones}
    corridors = build_initial_corridors()
    storms = build_initial_storms()
    vehicles = build_initial_vehicles()

    messages = asyncio.run(
        coordinator.handle_fleet_breakdown(
            tick=5,
            vehicles=vehicles,
            nodes_map=nodes,
            corridors=corridors,
            storms=storms,
            zones_map=zones_map,
            target_vehicle_id="TRUCK-01",
        )
    )

    assert len(messages) == 2
    assert messages[0].agent_name == "PathFinder-AI"
    assert messages[1].agent_name == "SwarmCommand-AI"
    assert messages[1].directive is not None
    assert messages[1].directive.strategy_code == "CARGO_RESCUE_HANDOFF"
    drone_02 = next(v for v in vehicles if v.id == "DRONE-02")
    assert drone_02.status in ("EN_ROUTE", "TRANSIT_TO_HUB", "REROUTED")
