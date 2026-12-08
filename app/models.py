"""Pydantic data models for the ReliefSwarm Autonomous Emergency Logistics Platform."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

SupplyType = Literal[
    "medical_kits",
    "clean_water",
    "mre_rations",
    "portable_generators",
]
VehicleType = Literal["TRUCK", "DRONE"]
VehicleStatus = Literal[
    "EN_ROUTE",
    "TRANSIT_TO_HUB",
    "REROUTED",
    "DELIVERING",
    "IDLE",
    "FAULT",
    "LOW_FUEL",
]
CorridorStatus = Literal["CLEAR", "CAUTION", "BLOCKED"]
RouteMode = Literal["SAFE_ACTIVE", "HUB_PICKUP", "REROUTED", "WEATHER_BLOCKED"]
AgentName = Literal[
    "WeatherGuard-AI",
    "StockPulse-AI",
    "PathFinder-AI",
    "SwarmCommand-AI",
]
SeverityLevel = Literal["INFO", "WARNING", "CRITICAL", "SUCCESS"]
EventType = Literal[
    "cyclone",
    "hospital_sos",
    "sos",
    "fleet_breakdown",
    "breakdown",
    "live_weather",
    "reset",
]
PriorityLevel = Literal["NORMAL", "HIGH", "CRITICAL"]


class StrategicDirective(BaseModel):
    """Structured decision schema produced by Gemini 2.5 Flash or deterministic fallback."""

    strategy_code: Literal[
        "NORTHERN_BYPASS_REROUTE",
        "MULTI_HUB_SPLIT_AIRLIFT",
        "CARGO_RESCUE_HANDOFF",
        "DIRECT_PRIORITY_DISPATCH",
        "NOMINAL_SWARM_MONITORING",
    ]
    priority_order: Literal["CRITICAL", "HIGH", "NORMAL"]
    rationale: str = Field(max_length=280)
    risk_tradeoff: str = Field(max_length=200)
    confidence: float = Field(ge=0.0, le=1.0)


class SupplyStock(BaseModel):
    """Inventory quantities across essential disaster relief categories."""

    medical_kits: int = Field(ge=0)
    clean_water: int = Field(ge=0)
    mre_rations: int = Field(ge=0)
    portable_generators: int = Field(ge=0)


class GeoNode(BaseModel):
    """Graph vertex representing a warehouse, hospital/relief zone, or junction."""

    id: str
    name: str
    node_type: Literal["WAREHOUSE", "ZONE", "JUNCTION"]
    lat: float = Field(ge=-90.0, le=90.0)
    lon: float = Field(ge=-180.0, le=180.0)


class RoadCorridor(BaseModel):
    """Highway corridor connecting two graph nodes."""

    id: str
    name: str
    from_node: str
    to_node: str
    distance_km: float = Field(gt=0.0)
    hazard_score: float = Field(default=0.0, ge=0.0, le=1.0)
    status: CorridorStatus = "CLEAR"
    waypoints: list[list[float]]


class StormCell(BaseModel):
    """Active meteorological hazard polygon monitored by WeatherGuard-AI."""

    id: str
    name: str
    category: str
    lat: float = Field(ge=-90.0, le=90.0)
    lon: float = Field(ge=-180.0, le=180.0)
    radius_km: float = Field(gt=0.0)
    wind_kmh: float = Field(ge=0.0)
    rainfall_mmh: float = Field(ge=0.0)
    flood_risk: float = Field(ge=0.0, le=1.0)
    severity: Literal["MODERATE", "SEVERE", "EXTREME"]
    source: Literal["SIMULATED", "LIVE_OPEN_METEO"] = "SIMULATED"


class Warehouse(BaseModel):
    """Regional emergency supply depot with capacity and live inventory."""

    id: str
    name: str
    code: str
    lat: float
    lon: float
    inventory: SupplyStock
    max_capacity: SupplyStock
    operational: bool = True


class ReliefZone(BaseModel):
    """Disaster relief camp or critical care hospital requiring supplies."""

    id: str
    name: str
    zone_type: Literal["HOSPITAL", "SHELTER"]
    lat: float
    lon: float
    population_affected: int = Field(ge=0)
    urgency: PriorityLevel = "NORMAL"
    burn_rate_per_hour: int = Field(ge=0)
    hours_to_depletion: float = Field(default=12.0, ge=0.0)
    needs: SupplyStock
    fulfilled_units: int = Field(default=0, ge=0)


class Vehicle(BaseModel):
    """Autonomous truck or heavy cargo drone tracked by PathFinder-AI."""

    id: str
    callsign: str
    vehicle_type: VehicleType
    status: VehicleStatus
    route_mode: RouteMode = "SAFE_ACTIVE"
    lat: float
    lon: float
    home_hub_id: str
    current_node_id: str
    target_zone_id: str | None = None
    pickup_hub_id: str | None = None
    cargo_type: SupplyType | None = None
    cargo_units: int = Field(default=0, ge=0)
    pending_supply_type: SupplyType | None = None
    pending_units: int = Field(default=0, ge=0)
    max_payload_units: int = Field(gt=0)
    fuel_pct: float = Field(ge=0.0, le=100.0)
    speed_kmh: float = Field(ge=0.0)
    eta_minutes: int = Field(default=0, ge=0)
    route_nodes: list[str] = Field(default_factory=list)
    route_coords: list[list[float]] = Field(default_factory=list)
    progress_idx: int = Field(default=0, ge=0)
    progress_frac: float = Field(default=0.0, ge=0.0, le=1.0)


class AgentMessage(BaseModel):
    """Structured multi-agent communication log with inspectable JSON handoff."""

    id: str
    tick: int
    timestamp: str
    agent_name: AgentName
    target_agent: str
    severity: SeverityLevel
    summary: str
    reasoning: str
    directive: StrategicDirective | None = None
    json_handoff: dict[str, Any]


class KpiMetrics(BaseModel):
    """Top-level command center telemetry metrics."""

    active_missions: int = Field(ge=0)
    lives_impacted: int = Field(ge=0)
    needs_fulfilled_units: int = Field(ge=0)
    fleet_readiness_pct: float = Field(ge=0.0, le=100.0)
    active_weather_hazards: int = Field(ge=0)
    consensus_latency_ms: float = Field(ge=0.0)


class WorldState(BaseModel):
    """Complete serializable snapshot served to the Command Center UI."""

    session_id: str
    tick: int
    timestamp: str
    llm_mode: str
    weather_source: Literal["SIMULATED", "LIVE_OPEN_METEO"]
    kpis: KpiMetrics
    nodes: list[GeoNode]
    corridors: list[RoadCorridor]
    storms: list[StormCell]
    warehouses: list[Warehouse]
    zones: list[ReliefZone]
    vehicles: list[Vehicle]
    agent_feed: list[AgentMessage]


class SimulateEventRequest(BaseModel):
    """Validated payload for /api/simulate/event."""

    event_type: EventType
    target_id: str | None = Field(default=None, max_length=64)


class ManualDispatchRequest(BaseModel):
    """Validated payload for /api/dispatch/manual."""

    zone_id: str = Field(min_length=2, max_length=64)
    supply_type: SupplyType
    quantity: int = Field(ge=10, le=2000)
    priority: PriorityLevel = "HIGH"
    vehicle_id: str | None = Field(default=None, max_length=64)


class InventoryAdjustRequest(BaseModel):
    """Validated payload for /api/inventory/adjust."""

    warehouse_id: str = Field(min_length=2, max_length=64)
    supply_type: SupplyType
    delta: int = Field(ge=-5000, le=5000)
