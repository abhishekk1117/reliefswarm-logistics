"""Thread-safe per-session simulation engine coordinating the 4-agent swarm."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone

from app.agents import (
    PathFinderAgent,
    StockPulseAgent,
    SwarmCommandAgent,
    WeatherGuardAgent,
)
from app.config import Settings, get_settings
from app.models import (
    AgentMessage,
    GeoNode,
    InventoryAdjustRequest,
    KpiMetrics,
    ManualDispatchRequest,
    ReliefZone,
    RoadCorridor,
    SimulateEventRequest,
    StormCell,
    StrategicDirective,
    Vehicle,
    Warehouse,
    WorldState,
)
from app.simulation_data import (
    build_initial_corridors,
    build_initial_nodes,
    build_initial_storms,
    build_initial_vehicles,
    build_initial_warehouses,
    build_initial_zones,
)


class SimulationEngine:
    """Encapsulates isolated world state for a session and dispatches multi-agent cycles."""

    def __init__(
        self,
        session_id: str = "default",
        settings: Settings | None = None,
    ) -> None:
        self.session_id = session_id
        self.settings = settings or get_settings()
        self._lock = threading.RLock()
        self.started_at = time.monotonic()

        self.weather_agent = WeatherGuardAgent(
            block_threshold=self.settings.hazard_block_threshold,
            caution_threshold=self.settings.hazard_caution_threshold,
        )
        self.inventory_agent = StockPulseAgent()
        self.routing_agent = PathFinderAgent(
            low_fuel_threshold=self.settings.low_fuel_threshold_pct,
        )
        self.coordinator = SwarmCommandAgent(
            settings=self.settings,
            weather_agent=self.weather_agent,
            inventory_agent=self.inventory_agent,
            routing_agent=self.routing_agent,
        )

        self.tick: int = 0
        self.last_latency_ms: float = 4.2
        self.weather_source: str = "SIMULATED"
        self.nodes: list[GeoNode] = []
        self.corridors: list[RoadCorridor] = []
        self.storms: list[StormCell] = []
        self.warehouses: list[Warehouse] = []
        self.zones: list[ReliefZone] = []
        self.vehicles: list[Vehicle] = []
        self.agent_feed: list[AgentMessage] = []
        self.reset()

    def reset(self) -> WorldState:
        """Reset all disaster telemetry, inventory, vehicles, and agent logs to initial state."""
        with self._lock:
            t0 = time.perf_counter()
            self.tick = 1
            self.weather_source = "SIMULATED"
            self.nodes = build_initial_nodes()
            self.corridors = build_initial_corridors()
            self.storms = build_initial_storms()
            self.warehouses = build_initial_warehouses()
            self.zones = build_initial_zones()
            self.vehicles = build_initial_vehicles()

            weather_report = self.weather_agent.evaluate_corridors(self.corridors, self.storms)
            self.inventory_agent.apply_burn_tick(self.zones)
            stock_report = self.inventory_agent.audit_hubs(self.warehouses, self.zones)

            self.agent_feed = [
                self.coordinator.make_message(
                    tick=self.tick,
                    agent_name="WeatherGuard-AI",
                    target_agent="StockPulse-AI",
                    severity="INFO",
                    summary=f"Initialized Gulf Coast sweep: {len(self.storms)} active squall cell monitored.",
                    reasoning="Baseline meteorological telemetry active across 21 highway corridors.",
                    json_handoff=weather_report,
                ),
                self.coordinator.make_message(
                    tick=self.tick,
                    agent_name="StockPulse-AI",
                    target_agent="PathFinder-AI",
                    severity="INFO",
                    summary=f"4 Regional Hubs online; {len(stock_report['priority_demand_zones'])} high-urgency relief zones flagged.",
                    reasoning="Computed burn-rate depletion runways across Medical Kits, Water, MREs, and Generators.",
                    json_handoff=stock_report,
                ),
                self.coordinator.make_message(
                    tick=self.tick,
                    agent_name="PathFinder-AI",
                    target_agent="SwarmCommand-AI",
                    severity="INFO",
                    summary="5 rescue units actively en route on safe corridors; HEAVY-DRONE-BRAVO on hot standby.",
                    reasoning="A* hazard-weighted routing locked across Gulf Coast network.",
                    json_handoff={
                        "active_units": [v.id for v in self.vehicles if v.status == "EN_ROUTE"],
                        "standby_units": [v.id for v in self.vehicles if v.status == "IDLE"],
                    },
                ),
                self.coordinator.make_message(
                    tick=self.tick,
                    agent_name="SwarmCommand-AI",
                    target_agent="ALL-UNITS",
                    severity="SUCCESS",
                    summary="Swarm Command Online: Autonomous multi-agent relief grid synchronized.",
                    reasoning=f"Session {self.session_id} initialized ({self.coordinator.llm_mode} reasoning).",
                    directive=StrategicDirective(
                        strategy_code="NOMINAL_SWARM_MONITORING",
                        priority_order="NORMAL",
                        rationale="All corridors open except coastal squall watch; maintaining continuous relief sorties.",
                        risk_tradeoff="Balanced reserve allocation across 4 regional depots.",
                        confidence=0.95,
                    ),
                    json_handoff={"status": "ONLINE", "session_id": self.session_id, "llm_mode": self.coordinator.llm_mode},
                ),
            ]
            self.last_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return self.snapshot()

    def _append_messages(self, messages: list[AgentMessage]) -> None:
        if not messages:
            return
        self.agent_feed.extend(messages)
        if len(self.agent_feed) > self.settings.max_log_entries:
            self.agent_feed = self.agent_feed[-self.settings.max_log_entries :]

    def _nodes_map(self) -> dict[str, GeoNode]:
        return {n.id: n for n in self.nodes}

    def _zones_map(self) -> dict[str, ReliefZone]:
        return {z.id: z for z in self.zones}

    def step(self) -> WorldState:
        """Advance the multi-agent simulation by one tick."""
        with self._lock:
            t0 = time.perf_counter()
            self.tick += 1
            msgs = self.coordinator.run_consensus_tick(
                tick=self.tick,
                storms=self.storms,
                corridors=self.corridors,
                warehouses=self.warehouses,
                zones=self.zones,
                vehicles=self.vehicles,
                nodes_map=self._nodes_map(),
                zones_map=self._zones_map(),
            )
            self._append_messages(msgs)
            self.last_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return self.snapshot()

    async def simulate_event(self, req: SimulateEventRequest) -> WorldState:
        """Inject a disaster chaos scenario and immediately run async swarm reactions."""
        if req.event_type == "reset":
            return self.reset()
        if req.event_type == "live_weather":
            return await self.sync_live_weather()

        t0 = time.perf_counter()
        with self._lock:
            self.tick += 1
            tick = self.tick
            nodes_map = self._nodes_map()
            zones_map = self._zones_map()

        if req.event_type == "cyclone":
            msgs = await self.coordinator.handle_cyclone_event(
                tick=tick,
                storms=self.storms,
                corridors=self.corridors,
                vehicles=self.vehicles,
                nodes_map=nodes_map,
            )
        elif req.event_type in ("hospital_sos", "sos"):
            msgs = await self.coordinator.handle_hospital_sos(
                tick=tick,
                warehouses=self.warehouses,
                zones=self.zones,
                vehicles=self.vehicles,
                nodes_map=nodes_map,
                corridors=self.corridors,
                storms=self.storms,
                target_zone_id=req.target_id,
            )
        elif req.event_type in ("fleet_breakdown", "breakdown"):
            msgs = await self.coordinator.handle_fleet_breakdown(
                tick=tick,
                vehicles=self.vehicles,
                nodes_map=nodes_map,
                corridors=self.corridors,
                storms=self.storms,
                zones_map=zones_map,
                target_vehicle_id=req.target_id,
            )
        else:
            msgs = []

        with self._lock:
            self._append_messages(msgs)
            self.last_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return self.snapshot()

    async def sync_live_weather(self) -> WorldState:
        """Poll real-time Open-Meteo Gulf Coast telemetry and re-evaluate corridors."""
        t0 = time.perf_counter()
        live_report = await self.weather_agent.sync_live_gulf_weather(self.storms, self.warehouses)

        with self._lock:
            self.tick += 1
            self.weather_source = "LIVE_OPEN_METEO" if live_report["live_api_connected"] else "SIMULATED"
            weather_report = self.weather_agent.evaluate_corridors(self.corridors, self.storms)
            reroutes = self.routing_agent.reroute_impacted_vehicles(
                self.vehicles, self._nodes_map(), self.corridors, self.storms
            )
            source_label = "Open-Meteo Live API" if live_report["live_api_connected"] else "Coastal Buoy Telemetry"
            self._append_messages(
                [
                    self.coordinator.make_message(
                        tick=self.tick,
                        agent_name="WeatherGuard-AI",
                        target_agent="PathFinder-AI",
                        severity="INFO",
                        summary=f"Synced {live_report['stations_polled']} Gulf Coast stations via {source_label}.",
                        reasoning="Updated storm cell wind & rainfall polygons from real-time meteorological feed.",
                        json_handoff={"live_sync": live_report, "corridor_eval": weather_report, "reroutes": reroutes},
                    )
                ]
            )
            self.last_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return self.snapshot()

    def manual_dispatch(self, req: ManualDispatchRequest) -> WorldState:
        """Execute an operator-requested relief dispatch routed through StockPulse-AI & PathFinder-AI."""
        with self._lock:
            t0 = time.perf_counter()
            zones_map = self._zones_map()
            if req.zone_id not in zones_map:
                raise KeyError(f"Unknown zone_id: {req.zone_id}")

            target_zone = zones_map[req.zone_id]
            target_zone.urgency = req.priority
            current_need = getattr(target_zone.needs, req.supply_type)
            setattr(target_zone.needs, req.supply_type, current_need + req.quantity)

            if req.vehicle_id:
                unit = next((v for v in self.vehicles if v.id == req.vehicle_id), None)
                if unit is None:
                    raise KeyError(f"Unknown vehicle_id: {req.vehicle_id}")
                if unit.status in ("FAULT", "LOW_FUEL"):
                    raise ValueError(f"Vehicle {unit.callsign} is unavailable ({unit.status})")
            else:
                healthy = sorted(
                    [v for v in self.vehicles if v.status not in ("FAULT", "LOW_FUEL")],
                    key=lambda v: (0 if v.status == "IDLE" else 1, -v.fuel_pct),
                )
                if not healthy:
                    raise ValueError("No healthy vehicles available for dispatch")
                unit = healthy[0]

            alloc = self.inventory_agent.allocate_supplies(
                self.warehouses,
                target_zone,
                req.supply_type,
                min(req.quantity, unit.max_payload_units),
            )
            if alloc["allocated_units"] <= 0:
                raise ValueError(f"Insufficient {req.supply_type} across all regional hubs")

            origin_hub = alloc["allocations"][0]["warehouse_id"]
            nodes_map = self._nodes_map()
            route_plan = self.routing_agent.find_safe_route(
                origin_hub,
                target_zone.id,
                nodes_map,
                self.corridors,
                vehicle_type=unit.vehicle_type,
                storms=self.storms,
            )
            if not route_plan["reachable"]:
                # Restore inventory if route is blocked
                wh = next(w for w in self.warehouses if w.id == origin_hub)
                setattr(
                    wh.inventory,
                    req.supply_type,
                    getattr(wh.inventory, req.supply_type) + alloc["allocated_units"],
                )
                raise ValueError(f"All corridors to {target_zone.name} are currently weather-blocked")

            mode = "REROUTED" if route_plan["used_bypass"] else "SAFE_ACTIVE"
            self.routing_agent.assign_mission(
                unit,
                origin_hub,
                target_zone,
                req.supply_type,
                alloc["allocated_units"],
                route_plan,
                nodes=nodes_map,
                corridors=self.corridors,
                storms=self.storms,
                route_mode=mode,
            )

            self.tick += 1
            self._append_messages(
                [
                    self.coordinator.make_message(
                        tick=self.tick,
                        agent_name="StockPulse-AI",
                        target_agent="PathFinder-AI",
                        severity="INFO",
                        summary=f"Manual Order: Allocated {alloc['allocated_units']} {req.supply_type} at {origin_hub} for {target_zone.name}.",
                        reasoning="Operator override processed with multi-hub reserve verification.",
                        json_handoff=alloc,
                    ),
                    self.coordinator.make_message(
                        tick=self.tick,
                        agent_name="SwarmCommand-AI",
                        target_agent=unit.callsign,
                        severity="SUCCESS",
                        summary=f"Dispatched {unit.callsign} ({unit.status}) -> {target_zone.name} (ETA {unit.eta_minutes}m).",
                        reasoning=f"PathFinder-AI locked zero-teleport trajectory via {origin_hub}.",
                        json_handoff={"vehicle": unit.id, "phase": unit.status, "route": route_plan},
                    ),
                ]
            )
            self.last_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return self.snapshot()

    def adjust_inventory(self, req: InventoryAdjustRequest) -> WorldState:
        """Manually restock or inject a supply shortage at a regional warehouse."""
        with self._lock:
            t0 = time.perf_counter()
            wh = next((w for w in self.warehouses if w.id == req.warehouse_id), None)
            if wh is None:
                raise KeyError(f"Unknown warehouse_id: {req.warehouse_id}")

            cur = getattr(wh.inventory, req.supply_type)
            cap = getattr(wh.max_capacity, req.supply_type)
            new_val = max(0, min(cap, cur + req.delta))
            setattr(wh.inventory, req.supply_type, new_val)

            self.tick += 1
            action_label = "Restocked" if req.delta >= 0 else "Injected shortage"
            self._append_messages(
                [
                    self.coordinator.make_message(
                        tick=self.tick,
                        agent_name="StockPulse-AI",
                        target_agent="SwarmCommand-AI",
                        severity="WARNING" if req.delta < 0 else "INFO",
                        summary=f"{action_label} at {wh.name}: {req.supply_type} now {new_val}/{cap}.",
                        reasoning="Regional hub stock levels updated via operator inspector.",
                        json_handoff={
                            "warehouse_id": wh.id,
                            "supply_type": req.supply_type,
                            "previous": cur,
                            "updated": new_val,
                            "delta": req.delta,
                        },
                    )
                ]
            )
            self.last_latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
            return self.snapshot()

    def snapshot(self) -> WorldState:
        """Build an immutable Pydantic WorldState snapshot for API responses."""
        with self._lock:
            active_missions = sum(
                1
                for v in self.vehicles
                if v.status in ("EN_ROUTE", "TRANSIT_TO_HUB", "REROUTED", "DELIVERING")
            )
            healthy_units = sum(
                1 for v in self.vehicles if v.status not in ("FAULT", "LOW_FUEL")
            )
            readiness = round((healthy_units / max(1, len(self.vehicles))) * 100.0, 1)
            blocked_count = sum(1 for c in self.corridors if c.status == "BLOCKED")
            kpis = KpiMetrics(
                active_missions=active_missions,
                lives_impacted=sum(z.population_affected for z in self.zones),
                needs_fulfilled_units=sum(z.fulfilled_units for z in self.zones),
                fleet_readiness_pct=readiness,
                active_weather_hazards=len(self.storms) + blocked_count,
                consensus_latency_ms=self.last_latency_ms,
            )
            return WorldState(
                session_id=self.session_id,
                tick=self.tick,
                timestamp=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                llm_mode=self.coordinator.llm_mode,
                weather_source=self.weather_source,  # type: ignore[arg-type]
                kpis=kpis,
                nodes=list(self.nodes),
                corridors=list(self.corridors),
                storms=list(self.storms),
                warehouses=list(self.warehouses),
                zones=list(self.zones),
                vehicles=list(self.vehicles),
                agent_feed=list(reversed(self.agent_feed)),
            )
