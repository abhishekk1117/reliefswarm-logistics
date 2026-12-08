/* Leaflet tactical map renderer with glowing routes, tooltips, fitBounds & vector markers */

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function popupNode(text) {
  const span = document.createElement("span");
  span.style.fontSize = "12px";
  span.style.color = "#f8fafc";
  span.textContent = text;
  return span;
}

const SVG_ICONS = {
  HOSPITAL:
    '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.4" aria-hidden="true"><path d="M12 5v14M5 12h14"/></svg>',
  SHELTER:
    '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2.1" aria-hidden="true"><path d="M3 20h18L12 4 3 20z"/><path d="M9.5 20v-5h5v5"/></svg>',
  TRUCK:
    '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="2" y="7" width="13" height="10" rx="1.5"/><path d="M15 10h4l3 3v4h-7v-7z"/><circle cx="7" cy="18.5" r="1.5"/><circle cx="18" cy="18.5" r="1.5"/></svg>',
  DRONE:
    '<svg width="13" height="13" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><circle cx="12" cy="12" r="2.5"/><path d="M5 5l4.5 4.5M19 5l-4.5 4.5M5 19l4.5-4.5M19 19l-4.5-4.5"/><circle cx="5" cy="5" r="2"/><circle cx="19" cy="5" r="2"/><circle cx="5" cy="19" r="2"/><circle cx="19" cy="19" r="2"/></svg>',
};

export function createDisasterMap() {
  const map = L.map("disaster-map", {
    center: [30.45, -91.7],
    zoom: 7,
    zoomControl: true,
  });

  // High-contrast dark tactical basemap (watermark-free Esri Dark Gray Canvas + Reference)
  L.tileLayer(
    "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Base/MapServer/tile/{z}/{y}/{x}",
    {
      attribution: "Tiles &copy; Esri &mdash; Esri, DeLorme, NAVTEQ",
      maxZoom: 16,
    }
  ).addTo(map);

  L.tileLayer(
    "https://server.arcgisonline.com/ArcGIS/rest/services/Canvas/World_Dark_Gray_Reference/MapServer/tile/{z}/{y}/{x}",
    {
      maxZoom: 16,
      opacity: 0.78,
    }
  ).addTo(map);

  const layers = {
    corridors: L.layerGroup().addTo(map),
    storms: L.layerGroup().addTo(map),
    routes: L.layerGroup().addTo(map),
    warehouses: L.layerGroup().addTo(map),
    zones: L.layerGroup().addTo(map),
    vehicles: L.layerGroup().addTo(map),
  };
  const vehicleMarkers = new Map();
  let hasAutoFitted = false;

  function fitToTheater(world) {
    const pts = [
      ...world.warehouses.map((w) => [w.lat, w.lon]),
      ...world.zones.map((z) => [z.lat, z.lon]),
      ...world.storms.map((s) => [s.lat, s.lon]),
    ];
    if (pts.length >= 2) {
      map.fitBounds(pts, { padding: [32, 32], maxZoom: 8 });
    }
  }

  function render(world, forceFit = false) {
    const { corridors, storms, warehouses, zones, vehicles } = world;
    if (!hasAutoFitted || forceFit) {
      fitToTheater(world);
      hasAutoFitted = true;
    }

    // 1. Road corridors
    layers.corridors.clearLayers();
    for (const c of corridors) {
      let color = "#24324f";
      let weight = 1.75;
      let dashArray = null;
      let opacity = 0.68;

      if (c.status === "BLOCKED") {
        color = "#f43f5e";
        weight = 3.5;
        dashArray = "7, 7";
        opacity = 0.94;
      } else if (c.status === "CAUTION") {
        color = "#f59e0b";
        weight = 2.5;
        dashArray = "4, 6";
        opacity = 0.82;
      }

      L.polyline(c.waypoints, { color, weight, dashArray, opacity })
        .bindTooltip(`${c.name} [${c.status}]`, { sticky: true })
        .bindPopup(popupNode(`${c.name} — ${c.status} (Hazard ${(c.hazard_score * 100).toFixed(0)}%)`))
        .addTo(layers.corridors);
    }

    // 2. Storm / Flood polygons
    layers.storms.clearLayers();
    for (const s of storms) {
      const color = s.severity === "EXTREME" ? "#f43f5e" : "#f59e0b";
      L.circle([s.lat, s.lon], {
        radius: s.radius_km * 1000,
        color,
        weight: 2,
        fillColor: color,
        fillOpacity: s.severity === "EXTREME" ? 0.22 : 0.14,
        className: "storm-pulse-circle",
      })
        .bindTooltip(`${s.name} · ${s.wind_kmh} km/h`)
        .bindPopup(
          popupNode(
            `${s.name} (${s.category}) · Wind ${s.wind_kmh} km/h · Rain ${s.rainfall_mmh} mm/h · Flood ${(s.flood_risk * 100).toFixed(0)}%`
          )
        )
        .addTo(layers.storms);
    }

    // 3. Active Vehicle Route Polylines (glowing Neon Cyan / pulsing Amber / dashed Violet)
    layers.routes.clearLayers();
    for (const v of vehicles) {
      if (!v.route_coords || v.route_coords.length < 2) continue;
      if (v.status === "IDLE" || v.status === "FAULT" || v.status === "LOW_FUEL") continue;

      const isPickup = v.status === "TRANSIT_TO_HUB" || v.route_mode === "HUB_PICKUP";
      const isReroute = v.route_mode === "REROUTED" || v.status === "REROUTED";
      const color = isPickup ? "#c084fc" : isReroute ? "#f59e0b" : "#38bdf8";
      const remaining = [[v.lat, v.lon], ...v.route_coords.slice(v.progress_idx + 1)];

      // Outer subtle glow layer + crisp core polyline
      L.polyline(remaining, {
        color,
        weight: 8,
        opacity: 0.18,
        interactive: false,
      }).addTo(layers.routes);

      L.polyline(remaining, {
        color,
        weight: v.vehicle_type === "DRONE" ? 2.5 : 3.5,
        dashArray: isPickup || v.vehicle_type === "DRONE" ? "6, 5" : null,
        opacity: 0.95,
        className: isReroute ? "route-glow-amber" : "",
      })
        .bindTooltip(`${v.callsign} -> ${v.target_zone_id} (ETA ${v.eta_minutes}m)`)
        .bindPopup(popupNode(`${v.callsign} [${v.status}] -> ${v.target_zone_id} · ETA ${v.eta_minutes}m`))
        .addTo(layers.routes);
    }

    // 4. Regional Warehouses
    layers.warehouses.clearLayers();
    for (const wh of warehouses) {
      const label = `${wh.name} (${wh.code})`;
      const icon = L.divIcon({
        className: "",
        html: `<button type="button" class="tac-node tac-warehouse mono" aria-label="${escapeHtml(label)}">${escapeHtml(wh.code)}</button>`,
        iconSize: [44, 23],
        iconAnchor: [22, 11],
      });
      L.marker([wh.lat, wh.lon], { icon, zIndexOffset: 200 })
        .bindTooltip(`${wh.name} (${wh.code})`)
        .bindPopup(
          popupNode(
            `${wh.name} (${wh.code}) · Med ${wh.inventory.medical_kits} | Water ${wh.inventory.clean_water} | MRE ${wh.inventory.mre_rations} | Gen ${wh.inventory.portable_generators}`
          )
        )
        .addTo(layers.warehouses);
    }

    // 5. Disaster Relief Zones
    layers.zones.clearLayers();
    for (const z of zones) {
      const urgencyCls = z.urgency === "CRITICAL" ? "is-critical" : z.urgency === "HIGH" ? "is-high" : "";
      const svg = SVG_ICONS[z.zone_type] || SVG_ICONS.SHELTER;
      const label = `${z.name}, urgency ${z.urgency}, ${z.hours_to_depletion}h runway`;
      const icon = L.divIcon({
        className: "",
        html: `<button type="button" class="tac-node tac-zone ${urgencyCls}" aria-label="${escapeHtml(label)}">${svg}</button>`,
        iconSize: [26, 26],
        iconAnchor: [13, 13],
      });
      L.marker([z.lat, z.lon], { icon, zIndexOffset: 300 })
        .bindTooltip(`${z.name} [${z.urgency}]`)
        .bindPopup(
          popupNode(
            `${z.name} [${z.urgency}] · Runway ${z.hours_to_depletion}h · Pop ${z.population_affected.toLocaleString()} · Needs Med ${z.needs.medical_kits} / Water ${z.needs.clean_water}`
          )
        )
        .addTo(layers.zones);
    }

    // 6. Active Rescue Vehicles
    for (const v of vehicles) {
      const statusCls =
        v.status === "FAULT" || v.status === "LOW_FUEL"
          ? "is-fault"
          : v.status === "TRANSIT_TO_HUB"
          ? "is-pickup"
          : v.status === "REROUTED"
          ? "is-rerouted"
          : v.status === "IDLE"
          ? "is-idle"
          : "";
      const svg = SVG_ICONS[v.vehicle_type] || SVG_ICONS.TRUCK;
      const label = `${v.callsign}, ${v.status}, fuel ${v.fuel_pct}%`;
      const icon = L.divIcon({
        className: "",
        html: `<button type="button" class="tac-node tac-vehicle ${statusCls}" aria-label="${escapeHtml(label)}">${svg}</button>`,
        iconSize: [26, 26],
        iconAnchor: [13, 13],
      });

      const cargoDesc =
        v.status === "TRANSIT_TO_HUB"
          ? `Picking up ${v.pending_units} ${v.pending_supply_type} at ${v.pickup_hub_id}`
          : v.cargo_units > 0
          ? `${v.cargo_units} ${v.cargo_type}`
          : "Standby";
      const popupText = `${v.callsign} [${v.status}] · Fuel ${v.fuel_pct}% · ${cargoDesc} · ETA ${v.eta_minutes}m`;

      if (vehicleMarkers.has(v.id)) {
        const existing = vehicleMarkers.get(v.id);
        existing.setLatLng([v.lat, v.lon]);
        existing.setIcon(icon);
        existing.setTooltipContent(`${v.callsign} [${v.status}]`);
        existing.setPopupContent(popupNode(popupText));
      } else {
        const marker = L.marker([v.lat, v.lon], { icon, zIndexOffset: 500 })
          .bindTooltip(`${v.callsign} [${v.status}]`)
          .bindPopup(popupNode(popupText));
        marker.addTo(layers.vehicles);
        vehicleMarkers.set(v.id, marker);
      }
    }
  }

  return { render, fitToTheater };
}
