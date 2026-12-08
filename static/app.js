/* ReliefSwarm Command Center Bootstrap & Event Coordinator */

import { apiRequest, stepSwarmExclusive } from "/static/js/api.js";
import { createDisasterMap } from "/static/js/map.js";
import {
  announce,
  populateDispatchForm,
  pulsePipelineSequence,
  renderFleet,
  renderKpis,
  renderMiniTelemetry,
  renderSwarmFeed,
  renderWarehouses,
  showConflictBanner,
} from "/static/js/ui.js";

const TICK_INTERVAL_MS = 2500;

const state = {
  autoRunning: true,
  world: null,
  openJsonIds: new Set(),
  bannerDismissed: false,
};

let disasterMap = null;

function renderAll(world, { forceFit = false, animatePipeline = false } = {}) {
  state.world = world;
  renderKpis(world, state.autoRunning);
  renderMiniTelemetry(world);
  disasterMap.render(world, forceFit);
  renderSwarmFeed(world.agent_feed, state.openJsonIds);
  renderWarehouses(world.warehouses, adjustStock);
  renderFleet(world.vehicles);
  populateDispatchForm(world);

  if (!state.bannerDismissed) {
    showConflictBanner(world);
  }
  if (animatePipeline) {
    pulsePipelineSequence();
  }
}

async function runTick() {
  try {
    const world = await stepSwarmExclusive();
    if (world) renderAll(world, { animatePipeline: true });
  } catch (err) {
    if (err.name !== "AbortError") {
      console.error("Swarm step error:", err);
    }
  }
}

async function adjustStock(warehouseId, supplyType, delta) {
  try {
    const world = await apiRequest("/api/inventory/adjust", {
      method: "POST",
      body: JSON.stringify({ warehouse_id: warehouseId, supply_type: supplyType, delta }),
    });
    renderAll(world, { animatePipeline: true });
    announce(`Updated ${supplyType} inventory at ${warehouseId}`);
  } catch (err) {
    console.error("Stock adjust failed:", err);
  }
}

async function withBusyButton(btn, action) {
  btn.setAttribute("aria-busy", "true");
  btn.disabled = true;
  try {
    return await action();
  } finally {
    btn.removeAttribute("aria-busy");
    btn.disabled = false;
  }
}

async function triggerChaosEvent(btn, eventType) {
  const feedback = document.getElementById("event-feedback");
  feedback.textContent = `Executing ${eventType}...`;
  state.bannerDismissed = false;
  await withBusyButton(btn, async () => {
    try {
      if (eventType === "reset") {
        state.openJsonIds.clear();
        document.getElementById("dispatch-status").textContent = "";
      }
      const world = await apiRequest("/api/simulate/event", {
        method: "POST",
        body: JSON.stringify({ event_type: eventType }),
      });
      renderAll(world, { forceFit: eventType === "reset", animatePipeline: true });
      const latest = world.agent_feed[0];
      feedback.textContent = latest ? latest.summary : `Event ${eventType} complete.`;
      announce(feedback.textContent);
    } catch (err) {
      feedback.textContent = `Error: ${err.message}`;
    }
  });
}

async function syncLiveWeather(btn) {
  const feedback = document.getElementById("event-feedback");
  feedback.textContent = "Polling Open-Meteo warehouse telemetry...";
  state.bannerDismissed = false;
  await withBusyButton(btn, async () => {
    try {
      const world = await apiRequest("/api/simulate/live-weather", { method: "POST" });
      renderAll(world, { animatePipeline: true });
      const latest = world.agent_feed[0];
      feedback.textContent = latest ? latest.summary : "Live meteorological sync complete.";
      announce(feedback.textContent);
    } catch (err) {
      feedback.textContent = `Weather sync error: ${err.message}`;
    }
  });
}

function setupTabs() {
  const tabs = Array.from(document.querySelectorAll('[role="tab"]'));
  const panels = Array.from(document.querySelectorAll('[role="tabpanel"]'));

  function selectTab(targetTab) {
    for (const tab of tabs) {
      const isSelected = tab === targetTab;
      tab.setAttribute("aria-selected", String(isSelected));
      tab.tabIndex = isSelected ? 0 : -1;
    }
    for (const panel of panels) {
      panel.hidden = panel.id !== targetTab.dataset.panel;
    }
  }

  for (const tab of tabs) {
    tab.addEventListener("click", () => selectTab(tab));
    tab.addEventListener("keydown", (e) => {
      const idx = tabs.indexOf(tab);
      let nextIdx = null;
      if (e.key === "ArrowRight") nextIdx = (idx + 1) % tabs.length;
      else if (e.key === "ArrowLeft") nextIdx = (idx - 1 + tabs.length) % tabs.length;
      else if (e.key === "Home") nextIdx = 0;
      else if (e.key === "End") nextIdx = tabs.length - 1;
      if (nextIdx !== null) {
        e.preventDefault();
        tabs[nextIdx].focus();
        selectTab(tabs[nextIdx]);
      }
    });
  }
}

function setupControls() {
  const toggleBtn = document.getElementById("btn-toggle-auto");
  toggleBtn.addEventListener("click", () => {
    state.autoRunning = !state.autoRunning;
    toggleBtn.setAttribute("aria-pressed", String(state.autoRunning));
    toggleBtn.textContent = state.autoRunning ? "Pause Auto-Tick" : "Resume Auto-Tick";
    if (state.world) renderKpis(state.world, state.autoRunning);
  });

  document.getElementById("btn-step-once").addEventListener("click", runTick);

  document.getElementById("btn-dismiss-conflict").addEventListener("click", () => {
    state.bannerDismissed = true;
    document.getElementById("conflict-banner").hidden = true;
  });

  for (const btn of document.querySelectorAll("[data-event]")) {
    btn.addEventListener("click", () => triggerChaosEvent(btn, btn.dataset.event));
  }

  document.getElementById("btn-live-weather").addEventListener("click", (e) => {
    syncLiveWeather(e.currentTarget);
  });

  const form = document.getElementById("manual-dispatch-form");
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const submitBtn = document.getElementById("btn-submit-dispatch");
    const statusEl = document.getElementById("dispatch-status");
    const fd = new FormData(form);
    const payload = {
      zone_id: fd.get("zone_id"),
      supply_type: fd.get("supply_type"),
      quantity: Number(fd.get("quantity")),
      priority: fd.get("priority"),
      vehicle_id: fd.get("vehicle_id") || null,
    };

    statusEl.textContent = "Routing via 4-Agent Swarm...";
    await withBusyButton(submitBtn, async () => {
      try {
        const world = await apiRequest("/api/dispatch/manual", {
          method: "POST",
          body: JSON.stringify(payload),
        });
        renderAll(world, { animatePipeline: true });
        statusEl.textContent = `Dispatched ${payload.quantity} ${payload.supply_type} -> ${payload.zone_id}.`;
        announce(statusEl.textContent);
      } catch (err) {
        statusEl.textContent = `Dispatch blocked: ${err.message}`;
      }
    });
  });
}

async function bootstrap() {
  disasterMap = createDisasterMap();
  setupTabs();
  setupControls();

  const initialWorld = await apiRequest("/api/state");
  renderAll(initialWorld, { forceFit: true, animatePipeline: true });

  setInterval(() => {
    if (state.autoRunning) runTick();
  }, TICK_INTERVAL_MS);
}

bootstrap();
