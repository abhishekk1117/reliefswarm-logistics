"""PathFinder-AI: Graph-based hazard-weighted A* routing, two-stage pickup, and live fleet telemetry."""

from __future__ import annotations

import heapq
from typing import Any

from app.agents.weather_agent import haversine_km
from app.models import (
    GeoNode,
    ReliefZone,
    RoadCorridor,
    RouteMode,
    StormCell,
    Vehicle,
)


class PathFinderAgent:
    """Computes safe A* routes weighted by weather hazards and tracks live vehicle GPS."""

    agent_name = "PathFinder-AI"

    def __init__(self, low_fuel_threshold: float = 18.0) -> None:
        self.low_fuel_threshold = low_fuel_threshold

    def _build_adjacency(
        self,
        corridors: list[RoadCorridor],
    ) -> dict[str, list[tuple[str, RoadCorridor]]]:
        adj: dict[str, list[tuple[str, RoadCorridor]]] = {}
        for c in corridors:
            adj.setdefault(c.from_node, []).append((c.to_node, c))
            adj.setdefault(c.to_node, []).append((c.from_node, c))
        return adj

    def find_safe_route(
        self,
        start_node_id: str,
        end_node_id: str,
        nodes: dict[str, GeoNode],
        corridors: list[RoadCorridor],
        vehicle_type: str = "TRUCK",
        storms: list[StormCell] | None = None,
    ) -> dict[str, Any]:
        """Compute minimum-cost safe path using A* with weather hazard penalties."""
        if start_node_id == end_node_id:
            node = nodes[start_node_id]
            return {
                "reachable": True,
                "route_nodes": [start_node_id],
                "route_coords": [[node.lat, node.lon]],
                "total_distance_km": 0.0,
                "used_bypass": False,
                "corridor_ids": [],
            }

        # Heavy cargo drones fly direct/offset high-altitude air corridors unless inside extreme eyewall
        if vehicle_type == "DRONE":
            start = nodes[start_node_id]
            end = nodes[end_node_id]
            mid_lat = (start.lat + end.lat) / 2.0
            mid_lon = (start.lon + end.lon) / 2.0
            detoured = False
            for storm in storms or []:
                if (
                    storm.severity == "EXTREME"
                    and haversine_km(mid_lat, mid_lon, storm.lat, storm.lon) < storm.radius_km * 0.75
                ):
                    mid_lat = storm.lat + (storm.radius_km * 0.9 / 111.32)
                    detoured = True
            dist = haversine_km(start.lat, start.lon, mid_lat, mid_lon) + haversine_km(
                mid_lat, mid_lon, end.lat, end.lon
            )
            return {
                "reachable": True,
                "route_nodes": [start_node_id, end_node_id],
                "route_coords": [[start.lat, start.lon], [mid_lat, mid_lon], [end.lat, end.lon]],
                "total_distance_km": round(dist, 1),
                "used_bypass": detoured,
                "corridor_ids": ["AIR-CORRIDOR"],
            }

        adj = self._build_adjacency(corridors)
        goal = nodes[end_node_id]

        heap: list[tuple[float, float, str, list[str], list[RoadCorridor]]] = [
            (0.0, 0.0, start_node_id, [start_node_id], [])
        ]
        best_g: dict[str, float] = {start_node_id: 0.0}

        while heap:
            _, g, curr, path_nodes, path_corrs = heapq.heappop(heap)
            if curr == end_node_id:
                coords = self._stitch_waypoints(path_nodes, path_corrs, nodes)
                total_km = round(sum(c.distance_km for c in path_corrs), 1)
                used_bypass = any(
                    n.startswith("JCT-") or n == "WH-SHV" for n in path_nodes[1:-1]
                ) or any(c.hazard_score >= 0.35 for c in path_corrs)
                return {
                    "reachable": True,
                    "route_nodes": path_nodes,
                    "route_coords": coords,
                    "total_distance_km": total_km,
                    "used_bypass": used_bypass,
                    "corridor_ids": [c.id for c in path_corrs],
                }

            if g > best_g.get(curr, float("inf")):
                continue

            for nxt, corr in adj.get(curr, []):
                if corr.status == "BLOCKED":
                    continue
                hazard_multiplier = 1.0 + (corr.hazard_score * 3.0)
                nxt_g = g + corr.distance_km * hazard_multiplier
                if nxt_g < best_g.get(nxt, float("inf")):
                    best_g[nxt] = nxt_g
                    h = haversine_km(nodes[nxt].lat, nodes[nxt].lon, goal.lat, goal.lon)
                    heapq.heappush(
                        heap,
                        (nxt_g + h, nxt_g, nxt, [*path_nodes, nxt], [*path_corrs, corr]),
                    )

        return {
            "reachable": False,
            "route_nodes": [],
            "route_coords": [],
            "total_distance_km": 0.0,
            "used_bypass": False,
            "corridor_ids": [],
        }

    def _stitch_waypoints(
        self,
        path_nodes: list[str],
        path_corrs: list[RoadCorridor],
        nodes: dict[str, GeoNode],
    ) -> list[list[float]]:
        """Build continuous coordinate polyline from ordered nodes and corridor waypoints."""
        if not path_corrs:
            n = nodes[path_nodes[0]]
            return [[n.lat, n.lon]]

        coords: list[list[float]] = []
        for idx, corr in enumerate(path_corrs):
            from_id = path_nodes[idx]
            seg_pts = (
                list(corr.waypoints)
                if corr.from_node == from_id
                else list(reversed(corr.waypoints))
            )
            if idx == 0:
                coords.extend(seg_pts)
            else:
                coords.extend(seg_pts[1:])
        return coords

    def nearest_node_id(self, lat: float, lon: float, nodes: dict[str, GeoNode]) -> str:
        """Return the ID of the closest graph node to a vehicle's GPS coordinates."""
        return min(
            nodes.values(),
            key=lambda n: haversine_km(lat, lon, n.lat, n.lon),
        ).id

    def reroute_impacted_vehicles(
        self,
        vehicles: list[Vehicle],
        nodes: dict[str, GeoNode],
        corridors: list[RoadCorridor],
        storms: list[StormCell],
    ) -> list[dict[str, Any]]:
        """Detect active trucks whose path traverses BLOCKED corridors and compute bypass routes."""
        blocked_edges: set[tuple[str, str]] = set()
        for c in corridors:
            if c.status == "BLOCKED":
                blocked_edges.add((c.from_node, c.to_node))
                blocked_edges.add((c.to_node, c.from_node))

        reroutes: list[dict[str, Any]] = []
        for v in vehicles:
            if v.status in ("IDLE", "FAULT", "LOW_FUEL", "DELIVERING"):
                continue
            dest_id = v.pickup_hub_id if v.status == "TRANSIT_TO_HUB" else v.target_zone_id
            if not dest_id or v.vehicle_type == "DRONE":
                continue

            intersects_block = any(
                (v.route_nodes[i], v.route_nodes[i + 1]) in blocked_edges
                for i in range(len(v.route_nodes) - 1)
            )
            if not intersects_block:
                continue

            anchor = self.nearest_node_id(v.lat, v.lon, nodes)
            plan = self.find_safe_route(
                anchor,
                dest_id,
                nodes,
                corridors,
                vehicle_type=v.vehicle_type,
                storms=storms,
            )
            if plan["reachable"]:
                old_route = list(v.route_nodes)
                v.current_node_id = anchor
                v.route_nodes = plan["route_nodes"]
                v.route_coords = [[v.lat, v.lon], *plan["route_coords"]]
                v.progress_idx = 0
                v.progress_frac = 0.0
                if v.status != "TRANSIT_TO_HUB":
                    v.status = "REROUTED"
                v.route_mode = "REROUTED"
                v.eta_minutes = max(12, int((plan["total_distance_km"] / max(30.0, v.speed_kmh)) * 60))
                reroutes.append(
                    {
                        "vehicle_id": v.id,
                        "callsign": v.callsign,
                        "target_zone": dest_id,
                        "previous_nodes": old_route,
                        "new_nodes": plan["route_nodes"],
                        "distance_km": plan["total_distance_km"],
                        "eta_minutes": v.eta_minutes,
                    }
                )
        return reroutes

    def advance_fleet_telemetry(
        self,
        vehicles: list[Vehicle],
        zones: dict[str, ReliefZone],
        nodes: dict[str, GeoNode],
        corridors: list[RoadCorridor],
        storms: list[StormCell],
    ) -> dict[str, Any]:
        """Advance GPS coordinates along active route polylines, transition pickup->delivery, and complete drops."""
        delivered: list[dict[str, Any]] = []
        distressed: list[dict[str, Any]] = []
        loaded_at_hub: list[dict[str, Any]] = []

        for v in vehicles:
            if v.status in ("FAULT", "LOW_FUEL"):
                distressed.append(
                    {
                        "vehicle_id": v.id,
                        "callsign": v.callsign,
                        "status": v.status,
                        "fuel_pct": v.fuel_pct,
                        "cargo_type": v.cargo_type,
                        "cargo_units": v.cargo_units,
                        "target_zone_id": v.target_zone_id,
                    }
                )
                continue

            if v.status == "DELIVERING":
                v.status = "IDLE"
                v.route_mode = "SAFE_ACTIVE"
                v.cargo_type = None
                v.cargo_units = 0
                v.target_zone_id = None
                v.pickup_hub_id = None
                v.pending_supply_type = None
                v.pending_units = 0
                v.route_nodes = []
                v.route_coords = []
                v.eta_minutes = 0
                continue

            if v.status == "IDLE" or len(v.route_coords) < 2:
                v.fuel_pct = min(100.0, round(v.fuel_pct + 12.0, 1))
                continue

            step_km = (v.speed_kmh / 60.0) * 14.0
            v.fuel_pct = max(0.0, round(v.fuel_pct - (0.45 if v.vehicle_type == "TRUCK" else 0.7), 1))

            if v.fuel_pct < self.low_fuel_threshold and (v.cargo_units > 0 or v.pending_units > 0):
                v.status = "LOW_FUEL"
                distressed.append(
                    {
                        "vehicle_id": v.id,
                        "callsign": v.callsign,
                        "status": v.status,
                        "fuel_pct": v.fuel_pct,
                        "cargo_type": v.cargo_type or v.pending_supply_type,
                        "cargo_units": v.cargo_units or v.pending_units,
                        "target_zone_id": v.target_zone_id,
                    }
                )
                continue

            remaining_step = step_km
            while remaining_step > 0 and v.progress_idx < len(v.route_coords) - 1:
                p1 = v.route_coords[v.progress_idx]
                p2 = v.route_coords[v.progress_idx + 1]
                seg_km = max(0.5, haversine_km(p1[0], p1[1], p2[0], p2[1]))
                dist_left_in_seg = seg_km * (1.0 - v.progress_frac)
                if remaining_step >= dist_left_in_seg:
                    remaining_step -= dist_left_in_seg
                    v.progress_idx += 1
                    v.progress_frac = 0.0
                    v.lat, v.lon = p2[0], p2[1]
                else:
                    v.progress_frac += remaining_step / seg_km
                    v.lat = round(p1[0] + (p2[0] - p1[0]) * v.progress_frac, 4)
                    v.lon = round(p1[1] + (p2[1] - p1[1]) * v.progress_frac, 4)
                    remaining_step = 0.0

            rem_km = 0.0
            for idx in range(v.progress_idx, len(v.route_coords) - 1):
                a, b = v.route_coords[idx], v.route_coords[idx + 1]
                frac = v.progress_frac if idx == v.progress_idx else 0.0
                rem_km += haversine_km(a[0], a[1], b[0], b[1]) * (1.0 - frac)
            v.eta_minutes = max(1, int((rem_km / max(30.0, v.speed_kmh)) * 60))

            # Check leg arrival
            if v.progress_idx >= len(v.route_coords) - 1:
                if v.status == "TRANSIT_TO_HUB" and v.pickup_hub_id and v.target_zone_id:
                    # Arrived at pickup depot: load cargo and start Leg 2 to target disaster zone
                    leg2 = self.find_safe_route(
                        v.pickup_hub_id,
                        v.target_zone_id,
                        nodes,
                        corridors,
                        vehicle_type=v.vehicle_type,
                        storms=storms,
                    )
                    if leg2["reachable"]:
                        v.current_node_id = v.pickup_hub_id
                        v.cargo_type = v.pending_supply_type
                        v.cargo_units = v.pending_units
                        v.pending_supply_type = None
                        v.pending_units = 0
                        v.pickup_hub_id = None
                        v.route_nodes = leg2["route_nodes"]
                        v.route_coords = leg2["route_coords"]
                        v.progress_idx = 0
                        v.progress_frac = 0.0
                        v.route_mode = "REROUTED" if leg2["used_bypass"] else "SAFE_ACTIVE"
                        v.status = "REROUTED" if leg2["used_bypass"] else "EN_ROUTE"
                        v.eta_minutes = max(8, int((leg2["total_distance_km"] / max(30.0, v.speed_kmh)) * 60))
                        loaded_at_hub.append(
                            {
                                "vehicle_id": v.id,
                                "callsign": v.callsign,
                                "hub_id": v.current_node_id,
                                "cargo_type": v.cargo_type,
                                "cargo_units": v.cargo_units,
                                "target_zone_id": v.target_zone_id,
                            }
                        )
                    else:
                        v.status = "IDLE"
                    continue

                target_id = v.target_zone_id
                if target_id and target_id in zones and v.cargo_type and v.cargo_units > 0:
                    zone = zones[target_id]
                    cur_need = getattr(zone.needs, v.cargo_type)
                    setattr(zone.needs, v.cargo_type, max(0, cur_need - v.cargo_units))
                    zone.fulfilled_units += v.cargo_units
                    if zone.urgency == "CRITICAL" and zone.needs.medical_kits < 120:
                        zone.urgency = "HIGH"
                    delivered.append(
                        {
                            "vehicle_id": v.id,
                            "callsign": v.callsign,
                            "zone_id": zone.id,
                            "zone_name": zone.name,
                            "cargo_type": v.cargo_type,
                            "units_delivered": v.cargo_units,
                        }
                    )
                v.current_node_id = self.nearest_node_id(v.lat, v.lon, nodes)
                v.status = "DELIVERING"
                v.eta_minutes = 0

        return {
            "agent": self.agent_name,
            "active_units": sum(
                1
                for v in vehicles
                if v.status in ("EN_ROUTE", "TRANSIT_TO_HUB", "REROUTED", "DELIVERING")
            ),
            "deliveries_completed": delivered,
            "loaded_at_hub": loaded_at_hub,
            "distressed_units": distressed,
        }

    def assign_mission(
        self,
        vehicle: Vehicle,
        origin_node_id: str,
        zone: ReliefZone,
        supply_type: str,
        units: int,
        route_plan: dict[str, Any],
        nodes: dict[str, GeoNode] | None = None,
        corridors: list[RoadCorridor] | None = None,
        storms: list[StormCell] | None = None,
        route_mode: RouteMode = "SAFE_ACTIVE",
    ) -> None:
        """Bind cargo and route geometry without teleporting vehicles across the map."""
        origin_node = nodes.get(origin_node_id) if nodes else None
        dist_to_hub = (
            haversine_km(vehicle.lat, vehicle.lon, origin_node.lat, origin_node.lon)
            if origin_node is not None
            else 0.0
        )

        # If vehicle is away from the pickup hub and we have graph context, route Leg 1 to pickup hub first!
        if origin_node is not None and dist_to_hub > 8.0 and nodes and corridors is not None:
            anchor = self.nearest_node_id(vehicle.lat, vehicle.lon, nodes)
            leg1 = self.find_safe_route(
                anchor,
                origin_node_id,
                nodes,
                corridors,
                vehicle_type=vehicle.vehicle_type,
                storms=storms,
            )
            if leg1["reachable"]:
                vehicle.current_node_id = anchor
                vehicle.pickup_hub_id = origin_node_id
                vehicle.target_zone_id = zone.id
                vehicle.cargo_type = None
                vehicle.cargo_units = 0
                vehicle.pending_supply_type = supply_type  # type: ignore[assignment]
                vehicle.pending_units = units
                vehicle.route_nodes = leg1["route_nodes"]
                vehicle.route_coords = [[vehicle.lat, vehicle.lon], *leg1["route_coords"]]
                vehicle.progress_idx = 0
                vehicle.progress_frac = 0.0
                vehicle.status = "TRANSIT_TO_HUB"
                vehicle.route_mode = "HUB_PICKUP"
                total_km = leg1["total_distance_km"] + route_plan["total_distance_km"]
                vehicle.eta_minutes = max(10, int((total_km / max(30.0, vehicle.speed_kmh)) * 60))
                return

        # Direct departure from current position / hub (no teleporting)
        vehicle.current_node_id = origin_node_id
        vehicle.pickup_hub_id = None
        vehicle.pending_supply_type = None
        vehicle.pending_units = 0
        vehicle.target_zone_id = zone.id
        vehicle.cargo_type = supply_type  # type: ignore[assignment]
        vehicle.cargo_units = units
        vehicle.route_nodes = route_plan["route_nodes"]
        coords = list(route_plan["route_coords"])
        if dist_to_hub > 0.5:
            coords = [[vehicle.lat, vehicle.lon], *coords]
        vehicle.route_coords = coords
        vehicle.progress_idx = 0
        vehicle.progress_frac = 0.0
        vehicle.status = "REROUTED" if route_mode == "REROUTED" else "EN_ROUTE"
        vehicle.route_mode = route_mode
        vehicle.eta_minutes = max(
            8,
            int((route_plan["total_distance_km"] / max(30.0, vehicle.speed_kmh)) * 60),
        )
