/* Pure DOM-safe UI renderers for KPIs, Pipeline Bar, Mini-Telemetry Strip, Conflict Banner, and Tabs */

const AGENT_TAG_CLASS = {
  "WeatherGuard-AI": "tag-weather",
  "StockPulse-AI": "tag-stock",
  "PathFinder-AI": "tag-path",
  "SwarmCommand-AI": "tag-cmd",
};

const SUPPLY_LABELS = {
  medical_kits: "Medical Kits",
  clean_water: "Clean Water",
  mre_rations: "MRE Food",
  portable_generators: "Generators",
};

function el(tag, className = "", text = null) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== null && text !== undefined) node.textContent = String(text);
  return node;
}

export function announce(message) {
  const region = document.getElementById("sr-announcer");
  if (region) region.textContent = message;
}

export function pulsePipelineSequence() {
  const nodes = Array.from(document.querySelectorAll(".pipe-node"));
  nodes.forEach((n) => n.classList.remove("is-active"));
  nodes.forEach((node, idx) => {
    setTimeout(() => {
      nodes.forEach((n) => n.classList.remove("is-active"));
      node.classList.add("is-active");
    }, idx * 140);
  });
}

export function showConflictBanner(world) {
  const banner = document.getElementById("conflict-banner");
  const badge = document.getElementById("conflict-badge");
  const whyEl = document.getElementById("conflict-why");
  const howEl = document.getElementById("conflict-how");

  const blocked = world.corridors.filter((c) => c.status === "BLOCKED");
  const rerouted = world.vehicles.filter((v) => v.status === "REROUTED");
  const criticalZones = world.zones.filter((z) => z.urgency === "CRITICAL");
  const faulted = world.vehicles.filter((v) => v.status === "FAULT" || v.status === "LOW_FUEL");

  if (blocked.length === 0 && criticalZones.length === 0 && faulted.length === 0) {
    banner.hidden = true;
    return;
  }

  if (blocked.length > 0) {
    badge.textContent = `CAT-4 CYCLONE · ${blocked.length} CORRIDORS SEVERED`;
    whyEl.textContent = `Why: WeatherGuard-AI flagged ${blocked.slice(0, 2).map((b) => b.id).join(", ")} above 0.70 flood/wind safety threshold.`;
    howEl.textContent =
      rerouted.length > 0
        ? `Resolution: PathFinder-AI rerouted ${rerouted.map((v) => v.callsign).join(", ")} onto US-59/I-49 Northern Bypass.`
        : "Resolution: SwarmCommand-AI locked Central I-10; heavy air-lift drones maintaining relief sorties.";
  } else if (criticalZones.length > 0) {
    badge.textContent = `CRITICAL HOSPITAL SOS · ${criticalZones[0].name}`;
    whyEl.textContent = `Why: ${criticalZones[0].name} depleted trauma medical reserves (${criticalZones[0].hours_to_depletion}h runway).`;
    howEl.textContent = "Resolution: StockPulse-AI split depot allocations & PathFinder-AI dispatched priority air/ground units.";
  } else if (faulted.length > 0) {
    badge.textContent = `FLEET ANOMALY · ${faulted[0].callsign}`;
    whyEl.textContent = `Why: ${faulted[0].callsign} reported ${faulted[0].status} (${faulted[0].fuel_pct}% fuel) mid-corridor.`;
    howEl.textContent = "Resolution: SwarmCommand-AI isolated faulted unit and reassigned stranded payload to nearest healthy unit.";
  }

  banner.hidden = false;
}

export function renderKpis(world, autoRunning) {
  const { kpis, tick, llm_mode, weather_source } = world;
  document.getElementById("kpi-missions").textContent = String(kpis.active_missions);
  document.getElementById("kpi-impact").textContent =
    `${kpis.lives_impacted.toLocaleString()} / ${kpis.needs_fulfilled_units.toLocaleString()}u`;
  document.getElementById("kpi-readiness").textContent = `${kpis.fleet_readiness_pct}%`;
  document.getElementById("kpi-hazards").textContent = String(kpis.active_weather_hazards);
  document.getElementById("kpi-latency").textContent = `${kpis.consensus_latency_ms} ms`;

  const tickBadge = document.getElementById("sim-tick-badge");
  tickBadge.querySelector("span:last-child").textContent = `${autoRunning ? "LIVE" : "PAUSED"} · TICK #${tick}`;

  const llmBadge = document.getElementById("llm-mode-badge");
  const aiLabel = llm_mode === "gemini-live" ? "GEMINI-2.5-FLASH" : "HYBRID ENGINE";
  const wxLabel = weather_source === "LIVE_OPEN_METEO" ? "OPEN-METEO LIVE" : "SIM TELEMETRY";
  llmBadge.querySelector("span:last-child").textContent = `${aiLabel} · ${wxLabel}`;
}

export function renderMiniTelemetry(world) {
  const supplyGrid = document.getElementById("mini-supply-bars");
  supplyGrid.replaceChildren();

  for (const [key, label] of Object.entries(SUPPLY_LABELS)) {
    const totalQty = world.warehouses.reduce((sum, w) => sum + w.inventory[key], 0);
    const totalCap = world.warehouses.reduce((sum, w) => sum + w.max_capacity[key], 0);
    const pct = Math.round((totalQty / Math.max(1, totalCap)) * 100);
    const color = pct < 30 ? "#f43f5e" : pct < 55 ? "#f59e0b" : "#10b981";

    const box = el("div", "mini-stat");
    const row = el("div", "mini-stat-row");
    row.append(el("span", "", label), el("span", "mono", `${pct}%`));
    const prog = el("progress", "stock-meter");
    prog.value = totalQty;
    prog.max = Math.max(1, totalCap);
    prog.style.setProperty("--meter-color", color);
    prog.setAttribute("aria-label", `Aggregate ${label} stock ${pct}%`);
    box.append(row, prog);
    supplyGrid.appendChild(box);
  }

  const missionGrid = document.getElementById("mini-mission-bars");
  missionGrid.replaceChildren();
  const active = world.vehicles.filter((v) => v.route_coords.length >= 2 && v.status !== "IDLE").slice(0, 3);

  if (active.length === 0) {
    const empty = el("span", "mono", "All units standing by at hubs.");
    empty.style.fontSize = "10.5px";
    empty.style.color = "var(--text-muted)";
    missionGrid.appendChild(empty);
    return;
  }

  for (const v of active) {
    const segCount = Math.max(1, v.route_coords.length - 1);
    const pct = Math.min(100, Math.round(((v.progress_idx + v.progress_frac) / segCount) * 100));
    const color = v.status === "REROUTED" ? "#f59e0b" : "#38bdf8";

    const box = el("div", "mini-stat");
    const row = el("div", "mini-stat-row");
    const shortId = v.id.replace("TRUCK-", "TRK-").replace("DRONE-", "DRN-");
    row.append(el("span", "mono", shortId), el("span", "mono", `${pct}% · ${v.eta_minutes}m`));
    const prog = el("progress", "stock-meter");
    prog.value = pct;
    prog.max = 100;
    prog.style.setProperty("--meter-color", color);
    prog.setAttribute("aria-label", `${v.callsign} mission completion ${pct}%`);
    box.append(row, prog);
    missionGrid.appendChild(box);
  }
}

export function renderSwarmFeed(feed, openJsonIds) {
  const list = document.getElementById("swarm-feed-list");
  list.replaceChildren();

  for (const item of feed) {
    const li = el("li", "card");
    const top = el("div", "card-top");

    const left = el("div", "");
    left.style.display = "flex";
    left.style.alignItems = "center";
    left.style.gap = "5px";
    const agentTag = el("span", `tag ${AGENT_TAG_CLASS[item.agent_name] || "tag-cmd"}`, item.agent_name);
    const arrow = el("span", "mono", `→ ${item.target_agent}`);
    arrow.style.fontSize = "10px";
    arrow.style.color = "var(--text-muted)";
    left.append(agentTag, arrow);

    const right = el("div", "");
    right.style.display = "flex";
    right.style.alignItems = "center";
    right.style.gap = "5px";
    const sevTag = el("span", `tag sev-${item.severity}`, item.severity);
    const ts = el("span", "mono", `T#${item.tick} · ${item.timestamp}`);
    ts.style.fontSize = "9.5px";
    ts.style.color = "var(--text-dim)";
    right.append(sevTag, ts);

    top.append(left, right);

    const summary = el("p", "feed-summary", item.summary);
    const reasoning = el("p", "feed-reasoning", item.reasoning);
    li.append(top, summary, reasoning);

    if (item.directive) {
      const dirBox = el("div", "directive-box");
      const title = el(
        "div",
        "mono",
        `DIRECTIVE: ${item.directive.strategy_code} · CONFIDENCE ${Math.round(item.directive.confidence * 100)}%`
      );
      title.style.fontSize = "10px";
      title.style.fontWeight = "700";
      title.style.color = "var(--accent-gold)";
      const tradeoff = el("div", "", `Tradeoff: ${item.directive.risk_tradeoff}`);
      tradeoff.style.marginTop = "2px";
      dirBox.append(title, tradeoff);
      li.appendChild(dirBox);
    }

    const details = el("details", "json-disclosure");
    if (openJsonIds.has(item.id)) details.open = true;
    details.addEventListener("toggle", () => {
      if (details.open) openJsonIds.add(item.id);
      else openJsonIds.delete(item.id);
    });

    const toggleSummary = el("summary", "mono", "View JSON Handoff");
    const pre = el("pre", "json-pre mono");
    pre.tabIndex = 0;
    pre.appendChild(el("code", "", JSON.stringify(item.json_handoff, null, 2)));
    details.append(toggleSummary, pre);

    li.appendChild(details);
    list.appendChild(li);
  }
}

export function renderWarehouses(warehouses, onAdjustStock) {
  const container = document.getElementById("warehouses-list");
  container.replaceChildren();

  for (const wh of warehouses) {
    const card = el("article", "card");
    const top = el("div", "card-top");
    const title = el("h3", "panel-title", `${wh.name} (${wh.code})`);
    const badge = el("span", "tag tag-stock mono", wh.operational ? "ONLINE" : "OFFLINE");
    top.append(title, badge);
    card.appendChild(top);

    for (const [key, label] of Object.entries(SUPPLY_LABELS)) {
      const qty = wh.inventory[key];
      const cap = wh.max_capacity[key];
      const pct = Math.round((qty / Math.max(1, cap)) * 100);
      const meterColor = pct < 25 ? "#f43f5e" : pct < 50 ? "#f59e0b" : "#10b981";

      const row = el("div", "stock-row");
      const meta = el("div", "stock-meta");
      const lbl = el("span", "mono", `${label}: ${qty}/${cap} (${pct}%)`);

      const actions = el("div", "stock-actions");
      const btnMinus = el("button", "btn-micro btn-micro-danger", "-Shortage");
      btnMinus.type = "button";
      btnMinus.setAttribute("aria-label", `Inject ${label} shortage at ${wh.name}`);
      btnMinus.addEventListener("click", () => onAdjustStock(wh.id, key, key === "portable_generators" ? -35 : -400));

      const btnPlus = el("button", "btn-micro btn-micro-mint", "+Restock");
      btnPlus.type = "button";
      btnPlus.setAttribute("aria-label", `Restock ${label} at ${wh.name}`);
      btnPlus.addEventListener("click", () => onAdjustStock(wh.id, key, key === "portable_generators" ? 35 : 400));

      actions.append(btnMinus, btnPlus);
      meta.append(lbl, actions);

      const prog = el("progress", "stock-meter");
      prog.value = qty;
      prog.max = cap;
      prog.style.setProperty("--meter-color", meterColor);
      prog.setAttribute("aria-label", `${wh.name} ${label} stock level`);

      row.append(meta, prog);
      card.appendChild(row);
    }

    container.appendChild(card);
  }
}

export function renderFleet(vehicles) {
  const container = document.getElementById("fleet-list");
  container.replaceChildren();

  for (const v of vehicles) {
    const card = el("article", "card");
    const top = el("div", "card-top");
    const title = el("h3", "panel-title", `${v.callsign} (${v.vehicle_type})`);

    const sev =
      v.status === "FAULT" || v.status === "LOW_FUEL"
        ? "sev-CRITICAL"
        : v.status === "REROUTED"
        ? "sev-WARNING"
        : v.status === "IDLE"
        ? "sev-INFO"
        : "sev-SUCCESS";
    const badge = el("span", `tag ${sev} mono`, v.status);
    top.append(title, badge);

    const stats = el(
      "p",
      "feed-reasoning mono",
      `Fuel ${v.fuel_pct}% · Speed ${v.speed_kmh} km/h · ETA ${v.eta_minutes}m`
    );

    const cargoText =
      v.status === "TRANSIT_TO_HUB"
        ? `Stage 1 Pickup: Heading to ${v.pickup_hub_id} for ${v.pending_units} ${SUPPLY_LABELS[v.pending_supply_type] || v.pending_supply_type} -> ${v.target_zone_id}`
        : v.cargo_units > 0
        ? `Payload: ${v.cargo_units}/${v.max_payload_units} ${SUPPLY_LABELS[v.cargo_type] || v.cargo_type} -> ${v.target_zone_id}`
        : `Standby at ${v.current_node_id} (Cap ${v.max_payload_units})`;

    const cargo = el("p", "feed-reasoning", cargoText);
    const route = el(
      "p",
      "feed-reasoning mono",
      v.route_nodes.length ? `Path: ${v.route_nodes.join(" → ")}` : "Path: Holding at depot"
    );
    route.style.fontSize = "10.5px";
    route.style.color = "var(--text-dim)";

    card.append(top, stats, cargo, route);
    container.appendChild(card);
  }
}

export function populateDispatchForm(world) {
  const zoneSelect = document.getElementById("dispatch-zone");
  const vehicleSelect = document.getElementById("dispatch-vehicle");

  if (zoneSelect.options.length === 0) {
    for (const z of world.zones) {
      const opt = el("option", "", `${z.name} (${z.urgency} · ${z.hours_to_depletion}h)`);
      opt.value = z.id;
      zoneSelect.appendChild(opt);
    }
  }
  if (vehicleSelect.options.length <= 1) {
    for (const v of world.vehicles) {
      const opt = el("option", "", `${v.callsign} (${v.vehicle_type})`);
      opt.value = v.id;
      vehicleSelect.appendChild(opt);
    }
  }
}
