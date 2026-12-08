"""StockPulse-AI: Multi-hub inventory auditing, burn-rate analytics, and split allocation."""

from __future__ import annotations

from typing import Any

from app.agents.weather_agent import haversine_km
from app.models import ReliefZone, SupplyType, Warehouse


class StockPulseAgent:
    """Audits regional hubs, detects low-stock thresholds, and computes split allocations."""

    agent_name = "StockPulse-AI"
    supply_keys: tuple[SupplyType, ...] = (
        "medical_kits",
        "clean_water",
        "mre_rations",
        "portable_generators",
    )

    def audit_hubs(
        self,
        warehouses: list[Warehouse],
        zones: list[ReliefZone],
    ) -> dict[str, Any]:
        """Produce a structured stock audit, burn-rate snapshot, and low-stock flags."""
        low_stock_alerts: list[dict[str, Any]] = []
        hub_totals: dict[str, dict[str, int]] = {}

        for wh in warehouses:
            inv = wh.inventory
            cap = wh.max_capacity
            hub_totals[wh.id] = inv.model_dump()
            for key in self.supply_keys:
                qty = getattr(inv, key)
                max_qty = max(1, getattr(cap, key))
                ratio = qty / max_qty
                if ratio < 0.22:
                    low_stock_alerts.append(
                        {
                            "warehouse_id": wh.id,
                            "warehouse_name": wh.name,
                            "supply_type": key,
                            "remaining_units": qty,
                            "fill_pct": round(ratio * 100.0, 1),
                        }
                    )

        critical_zones = [
            {
                "zone_id": z.id,
                "name": z.name,
                "urgency": z.urgency,
                "burn_rate_per_hour": z.burn_rate_per_hour,
                "hours_to_depletion": z.hours_to_depletion,
                "unmet_medical_kits": z.needs.medical_kits,
                "unmet_clean_water": z.needs.clean_water,
            }
            for z in zones
            if z.urgency in ("HIGH", "CRITICAL")
        ]

        return {
            "agent": self.agent_name,
            "hub_count": len(warehouses),
            "low_stock_alerts": low_stock_alerts,
            "priority_demand_zones": critical_zones,
            "total_burn_rate_per_hour": sum(z.burn_rate_per_hour for z in zones),
        }

    def allocate_supplies(
        self,
        warehouses: list[Warehouse],
        target_zone: ReliefZone,
        supply_type: SupplyType,
        requested_units: int,
    ) -> dict[str, Any]:
        """Allocate supplies from one or multiple hubs (split allocation) sorted by availability & distance."""
        candidates = sorted(
            [wh for wh in warehouses if wh.operational and getattr(wh.inventory, supply_type) > 0],
            key=lambda wh: (
                -min(requested_units, getattr(wh.inventory, supply_type)),
                haversine_km(wh.lat, wh.lon, target_zone.lat, target_zone.lon),
            ),
        )

        # Prefer single-hub fulfillment if closest capable hub has >= requested_units
        single_hub = next(
            (
                wh
                for wh in sorted(
                    candidates,
                    key=lambda w: haversine_km(w.lat, w.lon, target_zone.lat, target_zone.lon),
                )
                if getattr(wh.inventory, supply_type) >= requested_units
            ),
            None,
        )

        allocations: list[dict[str, Any]] = []
        remaining = requested_units

        if single_hub is not None:
            current_qty = getattr(single_hub.inventory, supply_type)
            setattr(single_hub.inventory, supply_type, current_qty - requested_units)
            allocations.append(
                {
                    "warehouse_id": single_hub.id,
                    "warehouse_name": single_hub.name,
                    "allocated_units": requested_units,
                    "distance_km": round(
                        haversine_km(single_hub.lat, single_hub.lon, target_zone.lat, target_zone.lon),
                        1,
                    ),
                }
            )
            remaining = 0
        else:
            for wh in candidates:
                if remaining <= 0:
                    break
                available = getattr(wh.inventory, supply_type)
                take = min(remaining, available)
                if take <= 0:
                    continue
                setattr(wh.inventory, supply_type, available - take)
                allocations.append(
                    {
                        "warehouse_id": wh.id,
                        "warehouse_name": wh.name,
                        "allocated_units": take,
                        "distance_km": round(
                            haversine_km(wh.lat, wh.lon, target_zone.lat, target_zone.lon),
                            1,
                        ),
                    }
                )
                remaining -= take

        fulfilled = requested_units - remaining
        return {
            "agent": self.agent_name,
            "zone_id": target_zone.id,
            "zone_name": target_zone.name,
            "supply_type": supply_type,
            "requested_units": requested_units,
            "allocated_units": fulfilled,
            "shortfall_units": remaining,
            "is_split_allocation": len(allocations) > 1,
            "allocations": allocations,
        }

    def apply_burn_tick(self, zones: list[ReliefZone]) -> None:
        """Compute realistic per-tick demand pressure and hours-to-depletion from each zone's burn_rate_per_hour."""
        for zone in zones:
            # Each simulation tick models ~4 minutes (1/15 hr) of disaster consumption
            tick_burn = max(1, round(zone.burn_rate_per_hour / 15.0))
            urgency_mult = 2 if zone.urgency == "CRITICAL" else 1

            zone.needs.clean_water = min(3500, zone.needs.clean_water + tick_burn * urgency_mult)
            zone.needs.mre_rations = min(2800, zone.needs.mre_rations + max(1, tick_burn // 2) * urgency_mult)
            if zone.urgency in ("HIGH", "CRITICAL"):
                zone.needs.medical_kits = min(1200, zone.needs.medical_kits + max(1, tick_burn // 3) * urgency_mult)

            total_unmet = (
                zone.needs.medical_kits
                + zone.needs.clean_water
                + zone.needs.mre_rations
            )
            # Estimate runway remaining before critical stock exhaustion
            rate = max(1, zone.burn_rate_per_hour)
            raw_hours = max(0.5, 24.0 - (total_unmet / (rate * 2.4)))
            zone.hours_to_depletion = round(raw_hours, 1)
