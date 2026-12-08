"""SwarmCommand-AI: Multi-agent consensus orchestrator with async Gemini structured directives."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import anyio

from app.agents.inventory_agent import StockPulseAgent
from app.agents.routing_agent import PathFinderAgent
from app.agents.weather_agent import WeatherGuardAgent
from app.config import Settings
from app.models import (
    AgentMessage,
    AgentName,
    GeoNode,
    ReliefZone,
    RoadCorridor,
    SeverityLevel,
    StormCell,
    StrategicDirective,
    SupplyType,
    Vehicle,
    Warehouse,
)

logger = logging.getLogger(__name__)


class SwarmCommandAgent:
    """Orchestrates consensus across WeatherGuard-AI, StockPulse-AI, and PathFinder-AI."""

    agent_name: AgentName = "SwarmCommand-AI"

    def __init__(
        self,
        settings: Settings,
        weather_agent: WeatherGuardAgent,
        inventory_agent: StockPulseAgent,
        routing_agent: PathFinderAgent,
    ) -> None:
        self.settings = settings
        self.weather_agent = weather_agent
        self.inventory_agent = inventory_agent
        self.routing_agent = routing_agent
        self._genai_client: Any = None
        self.llm_mode = "deterministic-hybrid"

        if settings.gemini_api_key:
            try:
                from google import genai  # type: ignore[import-untyped]

                self._genai_client = genai.Client(api_key=settings.gemini_api_key)
                self.llm_mode = "gemini-live"
            except Exception as exc:  # pragma: no cover - optional runtime dependency
                logger.warning("Failed to initialize google-genai client; falling back to deterministic mode: %s", exc)
                self._genai_client = None
                self.llm_mode = "deterministic-hybrid"

    def _now_iso(self) -> str:
        return datetime.now(timezone.utc).strftime("%H:%M:%S UTC")

    def make_message(
        self,
        tick: int,
        agent_name: AgentName,
        target_agent: str,
        severity: SeverityLevel,
        summary: str,
        reasoning: str,
        json_handoff: dict[str, Any],
        directive: StrategicDirective | None = None,
    ) -> AgentMessage:
        """Create a structured agent communication entry with inspectable JSON handoff."""
        return AgentMessage(
            id=f"msg-{uuid4().hex[:8]}",
            tick=tick,
            timestamp=self._now_iso(),
            agent_name=agent_name,
            target_agent=target_agent,
            severity=severity,
            summary=summary,
            reasoning=reasoning,
            directive=directive,
            json_handoff=json_handoff,
        )

    def _call_gemini_structured_sync(
        self,
        context_prompt: str,
        fallback: StrategicDirective,
    ) -> StrategicDirective:
        """Invoke google-genai with response_schema=StrategicDirective (runs in threadpool)."""
        if not self._genai_client:
            return fallback
        try:
            from google.genai import types  # type: ignore[import-untyped]

            response = self._genai_client.models.generate_content(
                model=self.settings.gemini_model,
                contents=(
                    "You are SwarmCommand-AI coordinating emergency disaster logistics. "
                    "Analyze the multi-agent telemetry and issue a structured StrategicDirective JSON.\n"
                    f"{context_prompt}"
                ),
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    response_schema=StrategicDirective,
                    temperature=0.2,
                ),
            )
            parsed = getattr(response, "parsed", None)
            if isinstance(parsed, StrategicDirective):
                return parsed
            raw_text = (getattr(response, "text", None) or "").strip()
            if raw_text:
                return StrategicDirective.model_validate_json(raw_text)
            return fallback
        except Exception as exc:  # pragma: no cover - network/quota resilient fallback
            logger.debug("Gemini structured directive fallback activated: %s", exc)
            return fallback

    async def synthesize_directive(
        self,
        context_prompt: str,
        fallback: StrategicDirective,
    ) -> StrategicDirective:
        """Non-blocking wrapper invoking Gemini structured output inside AnyIO worker thread."""
        if not self._genai_client:
            return fallback
        try:
            with anyio.fail_after(self.settings.gemini_timeout_s):
                return await anyio.to_thread.run_sync(
                    self._call_gemini_structured_sync,
                    context_prompt,
                    fallback,
                )
        except Exception as exc:
            logger.debug("Gemini async timeout/fallback: %s", exc)
            return fallback

    def run_consensus_tick(
        self,
        tick: int,
        storms: list[StormCell],
        corridors: list[RoadCorridor],
        warehouses: list[Warehouse],
        zones: list[ReliefZone],
        vehicles: list[Vehicle],
        nodes_map: dict[str, GeoNode],
        zones_map: dict[str, ReliefZone],
        emit_routine_logs: bool = True,
    ) -> list[AgentMessage]:
        """Execute one full 4-agent consensus cycle and return emitted messages."""
        emitted: list[AgentMessage] = []

        # 1. WeatherGuard-AI evaluates meteorological hazards
        self.weather_agent.drift_storms(storms, tick)
        weather_report = self.weather_agent.evaluate_corridors(corridors, storms)

        # 2. StockPulse-AI audits inventory and applies burn-rate depletion math
        self.inventory_agent.apply_burn_tick(zones)
        stock_report = self.inventory_agent.audit_hubs(warehouses, zones)

        # 3. PathFinder-AI checks active reroutes, advances two-stage fleet telemetry, detects faults
        reroutes = self.routing_agent.reroute_impacted_vehicles(vehicles, nodes_map, corridors, storms)
        fleet_report = self.routing_agent.advance_fleet_telemetry(
            vehicles, zones_map, nodes_map, corridors, storms
        )

        # 4. SwarmCommand-AI logs hub pickups, deliveries, reroutes, distressed units, idle auto-dispatch
        for loaded in fleet_report["loaded_at_hub"]:
            emitted.append(
                self.make_message(
                    tick=tick,
                    agent_name="StockPulse-AI",
                    target_agent=loaded["callsign"],
                    severity="INFO",
                    summary=f"{loaded['callsign']} loaded {loaded['cargo_units']} {loaded['cargo_type']} at {loaded['hub_id']} -> {loaded['target_zone_id']}.",
                    reasoning="Leg 1 hub transit complete; initiating Leg 2 relief delivery.",
                    json_handoff=loaded,
                )
            )

        for delivery in fleet_report["deliveries_completed"]:
            emitted.append(
                self.make_message(
                    tick=tick,
                    agent_name="SwarmCommand-AI",
                    target_agent="ALL-UNITS",
                    severity="SUCCESS",
                    summary=f"{delivery['callsign']} delivered {delivery['units_delivered']} {delivery['cargo_type']} to {delivery['zone_name']}.",
                    reasoning="Payload verified at destination relief camp; unit transitioning to standby.",
                    json_handoff=delivery,
                )
            )

        for rr in reroutes:
            emitted.append(
                self.make_message(
                    tick=tick,
                    agent_name="PathFinder-AI",
                    target_agent="SwarmCommand-AI",
                    severity="WARNING",
                    summary=f"Rerouted {rr['callsign']} via northern bypass ({rr['distance_km']} km, ETA {rr['eta_minutes']}m).",
                    reasoning="Primary corridor exceeded flood/wind safety threshold; A* computed safe inland bypass.",
                    json_handoff=rr,
                )
            )

        for distressed in fleet_report["distressed_units"]:
            reassigned = self._reassign_distressed_cargo(
                tick, distressed, vehicles, nodes_map, corridors, storms, zones_map
            )
            if reassigned:
                emitted.append(reassigned)

        idle_unit = next((v for v in vehicles if v.status == "IDLE" and v.fuel_pct >= 65.0), None)
        if idle_unit is not None and tick % 2 == 0:
            auto_msg = self._auto_dispatch_idle(
                tick, idle_unit, warehouses, zones, nodes_map, corridors, storms
            )
            if auto_msg:
                emitted.append(auto_msg)

        if emit_routine_logs and not emitted and tick % 2 == 1:
            emitted.extend(
                [
                    self.make_message(
                        tick=tick,
                        agent_name="WeatherGuard-AI",
                        target_agent="StockPulse-AI",
                        severity="WARNING" if weather_report["summary_metrics"]["blocked_count"] > 0 else "INFO",
                        summary=(
                            f"Scanned {len(corridors)} corridors: "
                            f"{weather_report['summary_metrics']['blocked_count']} blocked, "
                            f"{weather_report['summary_metrics']['caution_count']} caution."
                        ),
                        reasoning="Continuous sweep of storm cells, wind shear, and highway flood risk.",
                        json_handoff=weather_report,
                    ),
                    self.make_message(
                        tick=tick,
                        agent_name="StockPulse-AI",
                        target_agent="PathFinder-AI",
                        severity="INFO",
                        summary=(
                            f"Audited {len(warehouses)} depots; regional burn rate "
                            f"{stock_report['total_burn_rate_per_hour']} units/hr."
                        ),
                        reasoning="Updated time-to-depletion metrics across active hospitals and shelters.",
                        json_handoff=stock_report,
                    ),
                    self.make_message(
                        tick=tick,
                        agent_name="SwarmCommand-AI",
                        target_agent="ALL-UNITS",
                        severity="INFO",
                        summary=f"Swarm consensus nominal: {fleet_report['active_units']} active sorties maintaining corridor.",
                        reasoning="All agents synchronized across weather, inventory, and A* routing layers.",
                        json_handoff={"fleet_telemetry": fleet_report, "llm_mode": self.llm_mode},
                    ),
                ]
            )

        return emitted

    def _reassign_distressed_cargo(
        self,
        tick: int,
        distressed: dict[str, Any],
        vehicles: list[Vehicle],
        nodes_map: dict[str, GeoNode],
        corridors: list[RoadCorridor],
        storms: list[StormCell],
        zones_map: dict[str, ReliefZone],
        directive: StrategicDirective | None = None,
    ) -> AgentMessage | None:
        """Reassign cargo from a faulted/low-fuel vehicle to the nearest healthy unit."""
        target_id = distressed.get("target_zone_id")
        cargo_type = distressed.get("cargo_type")
        cargo_units = distressed.get("cargo_units", 0)
        if not target_id or not cargo_type or cargo_units <= 0 or target_id not in zones_map:
            return None

        src_unit = next((v for v in vehicles if v.id == distressed["vehicle_id"]), None)
        if src_unit is None:
            return None

        healthy = [
            v
            for v in vehicles
            if v.id != src_unit.id
            and v.status in ("IDLE", "DELIVERING")
            and v.fuel_pct >= 35.0
            and v.max_payload_units >= min(cargo_units, v.max_payload_units)
        ]
        if not healthy:
            return None

        rescue_unit = min(
            healthy,
            key=lambda v: (v.lat - src_unit.lat) ** 2 + (v.lon - src_unit.lon) ** 2,
        )
        zone = zones_map[target_id]
        anchor = self.routing_agent.nearest_node_id(rescue_unit.lat, rescue_unit.lon, nodes_map)
        route_plan = self.routing_agent.find_safe_route(
            anchor,
            zone.id,
            nodes_map,
            corridors,
            vehicle_type=rescue_unit.vehicle_type,
            storms=storms,
        )
        if not route_plan["reachable"]:
            return None

        transfer_units = min(cargo_units, rescue_unit.max_payload_units)
        self.routing_agent.assign_mission(
            rescue_unit,
            anchor,
            zone,
            cargo_type,
            transfer_units,
            route_plan,
            nodes=nodes_map,
            corridors=corridors,
            storms=storms,
            route_mode="REROUTED",
        )
        src_unit.cargo_units = max(0, src_unit.cargo_units - transfer_units)
        if src_unit.cargo_units == 0:
            src_unit.cargo_type = None
            src_unit.target_zone_id = None

        reason_text = (
            directive.rationale
            if directive
            else (
                f"{src_unit.callsign} flagged {src_unit.status} ({src_unit.fuel_pct}% fuel). "
                f"SwarmCommand-AI autonomously reassigned {transfer_units} {cargo_type} to {rescue_unit.callsign} for {zone.name}."
            )
        )
        return self.make_message(
            tick=tick,
            agent_name="SwarmCommand-AI",
            target_agent=rescue_unit.callsign,
            severity="CRITICAL",
            summary=f"Cargo rescue: {src_unit.callsign} -> {rescue_unit.callsign} ({transfer_units} {cargo_type} to {zone.name}).",
            reasoning=reason_text,
            directive=directive,
            json_handoff={
                "faulted_unit": distressed,
                "reassigned_unit": rescue_unit.id,
                "transfer_units": transfer_units,
                "route_nodes": route_plan["route_nodes"],
                "ai_directive": directive.model_dump() if directive else None,
            },
        )

    def _auto_dispatch_idle(
        self,
        tick: int,
        unit: Vehicle,
        warehouses: list[Warehouse],
        zones: list[ReliefZone],
        nodes_map: dict[str, GeoNode],
        corridors: list[RoadCorridor],
        storms: list[StormCell],
    ) -> AgentMessage | None:
        """Autonomously dispatch an idle vehicle to the lowest time-to-depletion relief zone."""
        priority_order = {"CRITICAL": 0, "HIGH": 1, "NORMAL": 2}
        sorted_zones = sorted(
            zones,
            key=lambda z: (priority_order.get(z.urgency, 2), z.hours_to_depletion),
        )
        target_zone = sorted_zones[0]
        supply_type: SupplyType = "medical_kits" if target_zone.needs.medical_kits >= 80 else "clean_water"
        requested = min(unit.max_payload_units, max(60, getattr(target_zone.needs, supply_type)))
        alloc = self.inventory_agent.allocate_supplies(warehouses, target_zone, supply_type, requested)
        if alloc["allocated_units"] <= 0:
            return None

        origin_hub = alloc["allocations"][0]["warehouse_id"]
        route_plan = self.routing_agent.find_safe_route(
            origin_hub,
            target_zone.id,
            nodes_map,
            corridors,
            vehicle_type=unit.vehicle_type,
            storms=storms,
        )
        if not route_plan["reachable"]:
            return None

        mode = "REROUTED" if route_plan["used_bypass"] else "SAFE_ACTIVE"
        self.routing_agent.assign_mission(
            unit,
            origin_hub,
            target_zone,
            supply_type,
            alloc["allocated_units"],
            route_plan,
            nodes=nodes_map,
            corridors=corridors,
            storms=storms,
            route_mode=mode,
        )
        return self.make_message(
            tick=tick,
            agent_name="SwarmCommand-AI",
            target_agent=unit.callsign,
            severity="INFO",
            summary=f"Auto-dispatched {unit.callsign}: {alloc['allocated_units']} {supply_type} -> {target_zone.name}.",
            reasoning=f"Allocated from {origin_hub} (depletion runway {target_zone.hours_to_depletion}h; route {route_plan['total_distance_km']} km).",
            json_handoff={"allocation": alloc, "route": route_plan},
        )

    async def handle_cyclone_event(
        self,
        tick: int,
        storms: list[StormCell],
        corridors: list[RoadCorridor],
        vehicles: list[Vehicle],
        nodes_map: dict[str, GeoNode],
    ) -> list[AgentMessage]:
        """Execute 4-agent chain reaction when a Category-4 Cyclone strikes Central Corridor."""
        cyclone = self.weather_agent.spawn_category4_cyclone(storms)
        weather_report = self.weather_agent.evaluate_corridors(corridors, storms)
        reroutes = self.routing_agent.reroute_impacted_vehicles(vehicles, nodes_map, corridors, storms)

        blocked_names = [b["corridor_id"] for b in weather_report["blocked_corridors"]]
        fallback_directive = StrategicDirective(
            strategy_code="NORTHERN_BYPASS_REROUTE",
            priority_order="CRITICAL",
            rationale=(
                f"Hurricane Kestrel (Cat-4, {cyclone.wind_kmh} km/h) severed Central I-10 ({', '.join(blocked_names[:3])}). "
                f"Approved {len(reroutes)} northern bypass reroute(s) via US-59/I-49/Alexandria."
            ),
            risk_tradeoff="Adds ~185 km transit distance on northern corridor in exchange for 0.0 flood hazard exposure.",
            confidence=0.94,
        )
        directive = await self.synthesize_directive(
            f"Category-4 Cyclone blocked {blocked_names}. PathFinder-AI rerouted {len(reroutes)} trucks onto US-59/I-49 northern bypass.",
            fallback_directive,
        )

        return [
            self.make_message(
                tick=tick,
                agent_name="WeatherGuard-AI",
                target_agent="PathFinder-AI",
                severity="CRITICAL",
                summary=f"ALERT: {cyclone.name} ({cyclone.wind_kmh} km/h) blocked {len(blocked_names)} Central I-10 corridors!",
                reasoning="Severe storm surge & 142 mm/h rainfall pushed flood risk to 0.95 across Central Basin.",
                json_handoff=weather_report,
            ),
            self.make_message(
                tick=tick,
                agent_name="PathFinder-AI",
                target_agent="SwarmCommand-AI",
                severity="WARNING",
                summary=f"Computed A* hazard-weighted bypass for {len(reroutes)} impacted unit(s) via US-59 / I-49 / Alexandria.",
                reasoning="All blocked corridors assigned infinite traversal cost; northern inland bypass verified clear.",
                json_handoff={"rerouted_units": reroutes, "blocked_corridors": blocked_names},
            ),
            self.make_message(
                tick=tick,
                agent_name="SwarmCommand-AI",
                target_agent="ALL-UNITS",
                severity="CRITICAL",
                summary=f"Swarm Consensus: Central Corridor locked; {len(reroutes)} unit(s) executing Amber Bypass.",
                reasoning=directive.rationale,
                directive=directive,
                json_handoff={
                    "ai_directive": directive.model_dump(),
                    "blocked_corridors": blocked_names,
                    "reroutes": reroutes,
                    "llm_mode": self.llm_mode,
                },
            ),
        ]

    async def handle_hospital_sos(
        self,
        tick: int,
        warehouses: list[Warehouse],
        zones: list[ReliefZone],
        vehicles: list[Vehicle],
        nodes_map: dict[str, GeoNode],
        corridors: list[RoadCorridor],
        storms: list[StormCell],
        target_zone_id: str | None = None,
    ) -> list[AgentMessage]:
        """Trigger Critical Hospital SOS: split multi-hub inventory + non-teleport dispatch."""
        target = next(
            (z for z in zones if z.id == (target_zone_id or "ZONE-NOLA")),
            zones[0],
        )
        target.urgency = "CRITICAL"
        target.needs.medical_kits += 480
        target.hours_to_depletion = max(0.8, round(target.hours_to_depletion * 0.45, 1))

        requested_units = 520
        alloc = self.inventory_agent.allocate_supplies(warehouses, target, "medical_kits", requested_units)

        candidates = sorted(
            [v for v in vehicles if v.status not in ("FAULT", "LOW_FUEL")],
            key=lambda v: (
                0 if v.status == "IDLE" else 1,
                0 if v.vehicle_type == "DRONE" else 1,
                -v.fuel_pct,
            ),
        )
        messages: list[AgentMessage] = [
            self.make_message(
                tick=tick,
                agent_name="StockPulse-AI",
                target_agent="PathFinder-AI",
                severity="CRITICAL",
                summary=(
                    f"HOSPITAL SOS ({target.name}): Allocated {alloc['allocated_units']} medical_kits "
                    f"across {len(alloc['allocations'])} hub(s)."
                ),
                reasoning=(
                    "Executed multi-hub split allocation to preserve strategic reserve buffers."
                    if alloc["is_split_allocation"]
                    else "Primary hub fulfilled emergency trauma surge request."
                ),
                json_handoff=alloc,
            )
        ]

        dispatched_units: list[dict[str, Any]] = []
        remaining_to_carry = alloc["allocated_units"]
        for hub_alloc in alloc["allocations"]:
            if remaining_to_carry <= 0 or not candidates:
                break
            unit = candidates.pop(0)
            carry = min(hub_alloc["allocated_units"], unit.max_payload_units)
            route_plan = self.routing_agent.find_safe_route(
                hub_alloc["warehouse_id"],
                target.id,
                nodes_map,
                corridors,
                vehicle_type=unit.vehicle_type,
                storms=storms,
            )
            if not route_plan["reachable"]:
                continue
            mode = "REROUTED" if route_plan["used_bypass"] else "SAFE_ACTIVE"
            self.routing_agent.assign_mission(
                unit,
                hub_alloc["warehouse_id"],
                target,
                "medical_kits",
                carry,
                route_plan,
                nodes=nodes_map,
                corridors=corridors,
                storms=storms,
                route_mode=mode,
            )
            dispatched_units.append(
                {
                    "vehicle_id": unit.id,
                    "callsign": unit.callsign,
                    "origin": hub_alloc["warehouse_id"],
                    "phase": unit.status,
                    "units": carry,
                    "eta_minutes": unit.eta_minutes,
                    "route_nodes": route_plan["route_nodes"],
                }
            )
            remaining_to_carry -= carry

        fallback_directive = StrategicDirective(
            strategy_code="MULTI_HUB_SPLIT_AIRLIFT",
            priority_order="CRITICAL",
            rationale=(
                f"Critical Insulin & O2 SOS at {target.name} ({target.hours_to_depletion}h runway). "
                f"Split {alloc['allocated_units']} kits across {len(alloc['allocations'])} hub(s) and scrambled {len(dispatched_units)} unit(s)."
            ),
            risk_tradeoff="Commits rapid-response drone/truck reserves in exchange for preventing trauma ward stockout.",
            confidence=0.96,
        )
        directive = await self.synthesize_directive(
            f"Critical SOS at {target.name} (depletion {target.hours_to_depletion}h). Split {alloc['allocated_units']} kits across {alloc['allocations']}, dispatched {dispatched_units}.",
            fallback_directive,
        )

        messages.append(
            self.make_message(
                tick=tick,
                agent_name="PathFinder-AI",
                target_agent="SwarmCommand-AI",
                severity="WARNING",
                summary=f"Locked optimal safe corridors for {len(dispatched_units)} SOS responder(s) to {target.name}.",
                reasoning="Selected fastest air/ground trajectories with two-stage depot staging where required.",
                json_handoff={"dispatched": dispatched_units},
            )
        )
        messages.append(
            self.make_message(
                tick=tick,
                agent_name="SwarmCommand-AI",
                target_agent="ALL-UNITS",
                severity="CRITICAL",
                summary=f"PRIORITY DISPATCH: Emergency Insulin & O2 en route to {target.name}.",
                reasoning=directive.rationale,
                directive=directive,
                json_handoff={
                    "ai_directive": directive.model_dump(),
                    "sos_zone": target.id,
                    "dispatched": dispatched_units,
                    "llm_mode": self.llm_mode,
                },
            )
        )
        return messages

    async def handle_fleet_breakdown(
        self,
        tick: int,
        vehicles: list[Vehicle],
        nodes_map: dict[str, GeoNode],
        corridors: list[RoadCorridor],
        storms: list[StormCell],
        zones_map: dict[str, ReliefZone],
        target_vehicle_id: str | None = None,
    ) -> list[AgentMessage]:
        """Simulate a sudden vehicle breakdown / low fuel and autonomously reassign cargo."""
        active = [
            v
            for v in vehicles
            if v.status in ("EN_ROUTE", "REROUTED") and v.cargo_units > 0 and v.target_zone_id
        ]
        if target_vehicle_id:
            victim = next((v for v in vehicles if v.id == target_vehicle_id), None)
        else:
            victim = active[0] if active else vehicles[0]

        if victim is None:
            return []

        victim.status = "LOW_FUEL" if victim.fuel_pct < 50 else "FAULT"
        victim.fuel_pct = min(victim.fuel_pct, 11.0)
        victim.speed_kmh = 0.0
        victim.eta_minutes = 0

        if victim.cargo_units == 0:
            victim.cargo_type = "medical_kits"
            victim.cargo_units = 140
            victim.target_zone_id = "ZONE-LCH"

        distressed_payload = {
            "vehicle_id": victim.id,
            "callsign": victim.callsign,
            "status": victim.status,
            "fuel_pct": victim.fuel_pct,
            "cargo_type": victim.cargo_type,
            "cargo_units": victim.cargo_units,
            "target_zone_id": victim.target_zone_id,
        }

        fallback_directive = StrategicDirective(
            strategy_code="CARGO_RESCUE_HANDOFF",
            priority_order="CRITICAL",
            rationale=(
                f"{victim.callsign} immobilized ({victim.status}, {victim.fuel_pct}% fuel). "
                f"Reassigning {victim.cargo_units} {victim.cargo_type} bound for {victim.target_zone_id}."
            ),
            risk_tradeoff="Consumes reserve unit readiness margin to preserve life-critical delivery SLA.",
            confidence=0.92,
        )
        directive = await self.synthesize_directive(
            f"Unit {victim.callsign} suffered {victim.status} with {victim.cargo_units} {victim.cargo_type} for {victim.target_zone_id}.",
            fallback_directive,
        )

        rescue_msg = self._reassign_distressed_cargo(
            tick,
            distressed_payload,
            vehicles,
            nodes_map,
            corridors,
            storms,
            zones_map,
            directive=directive,
        )
        messages = [
            self.make_message(
                tick=tick,
                agent_name="PathFinder-AI",
                target_agent="SwarmCommand-AI",
                severity="CRITICAL",
                summary=f"TELEMETRY FAULT: {victim.callsign} reported {victim.status} ({victim.fuel_pct}% fuel).",
                reasoning="Unit immobilized mid-corridor; requesting immediate autonomous cargo handoff.",
                json_handoff=distressed_payload,
            )
        ]
        if rescue_msg:
            messages.append(rescue_msg)
        else:
            messages.append(
                self.make_message(
                    tick=tick,
                    agent_name="SwarmCommand-AI",
                    target_agent="ALL-UNITS",
                    severity="WARNING",
                    summary=f"{victim.callsign} isolated; queued cargo for next returning unit.",
                    reasoning=directive.rationale,
                    directive=directive,
                    json_handoff={"queued_rescue": distressed_payload, "ai_directive": directive.model_dump()},
                )
            )
        return messages
