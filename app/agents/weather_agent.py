"""WeatherGuard-AI: Real-time storm telemetry & corridor flood/wind hazard evaluation."""

from __future__ import annotations

import logging
import math
from typing import Any

import httpx

from app.models import CorridorStatus, RoadCorridor, StormCell, Warehouse

logger = logging.getLogger(__name__)


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Compute great-circle distance in kilometers between two WGS84 points."""
    r_km = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    d_phi = math.radians(lat2 - lat1)
    d_lam = math.radians(lon2 - lon1)
    a = (
        math.sin(d_phi / 2.0) ** 2
        + math.cos(phi1) * math.cos(phi2) * math.sin(d_lam / 2.0) ** 2
    )
    return 2.0 * r_km * math.atan2(math.sqrt(a), math.sqrt(max(0.0, 1.0 - a)))


def point_to_segment_km(
    p_lat: float,
    p_lon: float,
    a_lat: float,
    a_lon: float,
    b_lat: float,
    b_lon: float,
) -> float:
    """Approximate minimum distance (km) from point P to segment AB using local equirectangular projection."""
    cos_lat = math.cos(math.radians(p_lat))
    km_per_deg_lat = 111.32
    km_per_deg_lon = 111.32 * max(0.1, cos_lat)

    ax = (a_lon - p_lon) * km_per_deg_lon
    ay = (a_lat - p_lat) * km_per_deg_lat
    bx = (b_lon - p_lon) * km_per_deg_lon
    by = (b_lat - p_lat) * km_per_deg_lat

    dx, dy = bx - ax, by - ay
    seg_len_sq = dx * dx + dy * dy
    if seg_len_sq <= 1e-9:
        return math.hypot(ax, ay)
    t = max(0.0, min(1.0, -(ax * dx + ay * dy) / seg_len_sq))
    proj_x = ax + t * dx
    proj_y = ay + t * dy
    return math.hypot(proj_x, proj_y)


class WeatherGuardAgent:
    """Monitors meteorological storm cells and computes corridor hazard scores."""

    agent_name = "WeatherGuard-AI"

    def __init__(
        self,
        block_threshold: float = 0.70,
        caution_threshold: float = 0.35,
    ) -> None:
        self.block_threshold = block_threshold
        self.caution_threshold = caution_threshold

    def corridor_storm_hazard(
        self,
        corridor: RoadCorridor,
        storms: list[StormCell],
    ) -> tuple[float, str | None]:
        """Return (hazard_score 0..1, impacting_storm_id) for a corridor."""
        max_hazard = 0.0
        impacting_storm: str | None = None
        pts = corridor.waypoints
        if len(pts) < 2:
            return 0.0, None

        for storm in storms:
            min_dist = min(
                point_to_segment_km(
                    storm.lat,
                    storm.lon,
                    pts[i][0],
                    pts[i][1],
                    pts[i + 1][0],
                    pts[i + 1][1],
                )
                for i in range(len(pts) - 1)
            )
            if min_dist <= storm.radius_km * 1.15:
                proximity = max(0.0, 1.0 - (min_dist / (storm.radius_km * 1.15)))
                wind_factor = min(1.0, storm.wind_kmh / 210.0)
                score = min(
                    1.0,
                    round(
                        0.55 * storm.flood_risk
                        + 0.30 * wind_factor
                        + 0.35 * proximity,
                        3,
                    ),
                )
                if min_dist <= storm.radius_km * 0.75 and storm.severity == "EXTREME":
                    score = max(score, 0.88)
                if score > max_hazard:
                    max_hazard = score
                    impacting_storm = storm.id

        return max_hazard, impacting_storm

    def evaluate_corridors(
        self,
        corridors: list[RoadCorridor],
        storms: list[StormCell],
    ) -> dict[str, Any]:
        """Update hazard scores/statuses across all corridors and emit a structured alert JSON."""
        blocked: list[dict[str, Any]] = []
        caution: list[dict[str, Any]] = []

        for corridor in corridors:
            score, storm_id = self.corridor_storm_hazard(corridor, storms)
            corridor.hazard_score = score
            if score >= self.block_threshold:
                status: CorridorStatus = "BLOCKED"
                blocked.append(
                    {
                        "corridor_id": corridor.id,
                        "name": corridor.name,
                        "hazard_score": score,
                        "storm_id": storm_id,
                    }
                )
            elif score >= self.caution_threshold:
                status = "CAUTION"
                caution.append(
                    {
                        "corridor_id": corridor.id,
                        "name": corridor.name,
                        "hazard_score": score,
                        "storm_id": storm_id,
                    }
                )
            else:
                status = "CLEAR"
            corridor.status = status

        max_wind = max((s.wind_kmh for s in storms), default=0.0)
        max_flood = max((s.flood_risk for s in storms), default=0.0)

        return {
            "agent": self.agent_name,
            "active_storms": [
                {
                    "id": s.id,
                    "name": s.name,
                    "category": s.category,
                    "wind_kmh": s.wind_kmh,
                    "rainfall_mmh": s.rainfall_mmh,
                    "flood_risk": s.flood_risk,
                    "radius_km": s.radius_km,
                }
                for s in storms
            ],
            "blocked_corridors": blocked,
            "caution_corridors": caution,
            "summary_metrics": {
                "blocked_count": len(blocked),
                "caution_count": len(caution),
                "peak_wind_kmh": max_wind,
                "peak_flood_risk": round(max_flood, 2),
            },
        }

    def drift_storms(self, storms: list[StormCell], tick: int) -> None:
        """Apply subtle realistic meteorological oscillation during simulation ticks."""
        for idx, storm in enumerate(storms):
            phase = (tick + idx * 3) * 0.35
            storm.lat = round(storm.lat + math.sin(phase) * 0.008, 4)
            storm.lon = round(storm.lon + math.cos(phase) * 0.008, 4)

    def spawn_category4_cyclone(self, storms: list[StormCell]) -> StormCell:
        """Inject a Category-4 Cyclone blocking the Central I-10 Corridor."""
        cyclone_id = "CYCLONE-VORTEX-4"
        existing = next((s for s in storms if s.id == cyclone_id), None)
        cyclone = StormCell(
            id=cyclone_id,
            name="Hurricane Kestrel (Cat-4)",
            category="Category 4 Cyclone",
            lat=30.16,
            lon=-92.62,
            radius_km=74.0,
            wind_kmh=228.0,
            rainfall_mmh=142.0,
            flood_risk=0.95,
            severity="EXTREME",
            source="SIMULATED",
        )
        if existing is not None:
            storms.remove(existing)
        storms.append(cyclone)
        return cyclone

    async def sync_live_gulf_weather(
        self,
        storms: list[StormCell],
        warehouses: list[Warehouse] | None = None,
    ) -> dict[str, Any]:
        """Fetch live Open-Meteo wind & precipitation for regional warehouse coordinates."""
        stations = (
            [
                {"id": wh.id, "name": wh.name, "lat": wh.lat, "lon": wh.lon}
                for wh in warehouses
            ]
            if warehouses
            else [
                {"id": "WH-HOU", "name": "Houston Logistics Hub", "lat": 29.7604, "lon": -95.3698},
                {"id": "WH-SHV", "name": "Shreveport Northern Reserve", "lat": 32.5252, "lon": -93.7502},
                {"id": "WH-BTR", "name": "Baton Rouge Central Depot", "lat": 30.4515, "lon": -91.1871},
                {"id": "WH-MOB", "name": "Mobile Eastern Supply Base", "lat": 30.6954, "lon": -88.0399},
            ]
        )
        lats = ",".join(str(st["lat"]) for st in stations)
        lons = ",".join(str(st["lon"]) for st in stations)
        url = (
            "https://api.open-meteo.com/v1/forecast"
            f"?latitude={lats}&longitude={lons}&current=precipitation,rain,wind_speed_10m"
        )

        readings: list[dict[str, Any]] = []
        live_ok = False
        try:
            async with httpx.AsyncClient(timeout=4.0) as client:
                resp = await client.get(url)
                resp.raise_for_status()
                data = resp.json()
                items = data if isinstance(data, list) else [data]
                for st, payload in zip(stations, items):
                    cur = payload.get("current", {})
                    readings.append(
                        {
                            "station_id": st["id"],
                            "name": st["name"],
                            "lat": st["lat"],
                            "lon": st["lon"],
                            "wind_kmh": float(cur.get("wind_speed_10m", 18.0)),
                            "rainfall_mmh": float(cur.get("precipitation", 0.0)),
                        }
                    )
                live_ok = bool(readings)
        except Exception as exc:
            logger.info("Open-Meteo live sync unavailable (%s); using coastal station telemetry fallback", exc)
            readings = [
                {
                    "station_id": st["id"],
                    "name": st["name"],
                    "lat": st["lat"],
                    "lon": st["lon"],
                    "wind_kmh": 38.0 if idx == 0 else 22.0,
                    "rainfall_mmh": 16.0 if idx == 0 else 2.5,
                }
                for idx, st in enumerate(stations)
            ]

        # Replace previous live Open-Meteo cells while preserving injected chaos storms
        storms[:] = [s for s in storms if s.source != "LIVE_OPEN_METEO"]
        created_cells: list[StormCell] = []
        for r in readings:
            wind = r["wind_kmh"]
            rain = r["rainfall_mmh"]
            flood_risk = round(min(1.0, max(0.15, rain / 55.0 + wind / 180.0)), 2)
            if wind >= 25.0 or rain >= 4.0 or r["station_id"] == stations[0]["id"]:
                severity = (
                    "EXTREME"
                    if (wind >= 110.0 or rain >= 45.0)
                    else "SEVERE"
                    if (wind >= 55.0 or rain >= 18.0)
                    else "MODERATE"
                )
                cell = StormCell(
                    id=f"LIVE-{r['station_id']}",
                    name=f"Live Weather: {r['name']}",
                    category="Live Open-Meteo Telemetry" if live_ok else "Coastal Buoy Telemetry",
                    lat=r["lat"],
                    lon=r["lon"],
                    radius_km=42.0 if severity == "MODERATE" else 64.0,
                    wind_kmh=round(wind, 1),
                    rainfall_mmh=round(rain, 1),
                    flood_risk=flood_risk,
                    severity=severity,
                    source="LIVE_OPEN_METEO" if live_ok else "SIMULATED",
                )
                storms.append(cell)
                created_cells.append(cell)

        return {
            "live_api_connected": live_ok,
            "stations_polled": len(readings),
            "readings": readings,
            "active_live_cells": [c.id for c in created_cells],
        }
