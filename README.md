# ReliefSwarm — Autonomous Emergency Response & Supply Chain Logistics Swarm

An AI-powered disaster response and supply chain coordination platform built with **Python 3.11 + FastAPI + Uvicorn**, **Gemini (`google-genai`) Structured Directives**, **Open-Meteo Live Weather Telemetry**, and an **Obsidian & Champagne** tactical Command Center UI.

---

## System Architecture

```
+-----------------------------------------------------------------------------------+
|       OBSIDIAN & CHAMPAGNE COMMAND CENTER (static/index.html + static/js/)        |
|  - Top KPI Strip (tabular-nums) + Live 4-Node Consensus Pipeline Bar              |
|  - Dark Tactical Map (fitBounds, Glowing Routes, Vector SVG Markers, Tooltips)    |
|  - Swarm Conflict Resolution Banner + Pinned Supply & Mission Telemetry Strip     |
|  - Chaos & Open-Meteo Simulator + Swarm Terminal ("View JSON Handoff") + Tabs   |
+-----------------------------------------+-----------------------------------------+
                                          | REST JSON (/api/*) + X-Session-ID Isolation
                                          v
+-----------------------------------------------------------------------------------+
|                        FASTAPI APPLICATION SERVER (app/main.py)                   |
|  GET /health {"status":"healthy","agents":4} | GET /api/state | POST /api/swarm/step|
|  POST /api/simulate/event | POST /api/simulate/live-weather | POST /api/dispatch/*|
|  - Per-Tab LRU SessionStore (app/session_store.py) + Per-IP Rate Limiter          |
+-----------------------------------------+-----------------------------------------+
                                          | Thread-Safe Per-Session Engine (app/state.py)
                                          v
+-----------------------------------------------------------------------------------+
|                     4-AGENT AUTONOMOUS SWARM (app/agents/)                        |
|                                                                                   |
|  1. WeatherGuard-AI (weather_agent.py)                                            |
|     Storm polygons + Open-Meteo warehouse wind/rain sync -> Corridor Alerts       |
|         |  (WeatherAssessment JSON)                                               |
|         v                                                                         |
|  2. StockPulse-AI (inventory_agent.py)                                            |
|     Burn-rate depletion runways & multi-hub split inventory allocations           |
|         |  (AllocationPlan JSON)                                                  |
|         v                                                                         |
|  3. PathFinder-AI (routing_agent.py)                                              |
|     Hazard-weighted A* routing + zero-teleport two-stage hub pickup -> delivery   |
|         |  (Route & FleetTelemetry JSON)                                          |
|         v                                                                         |
|  4. SwarmCommand-AI (coordinator_agent.py)                                        |
|     Async Gemini 2.5 Flash Structured Directives (response_schema) + fallback     |
+-----------------------------------------------------------------------------------+
```

---

## Problem Statement → Module Mapping

| Problem Statement Requirement | Code Module & Implementation |
| :--- | :--- |
| **1. Monitor weather conditions** | `app/agents/weather_agent.py` (`WeatherGuardAgent`: evaluates storm polygons, point-to-segment corridor hazard scores, and live Open-Meteo telemetry at regional warehouse coordinates). |
| **2. Track vehicle locations & telemetry** | `app/agents/routing_agent.py` (`PathFinderAgent.advance_fleet_telemetry`: tracks live GPS coordinates, fuel %, speed, payload, ETA, and breakdown/low-fuel detection across 6 units). |
| **3. Identify available supplies** | `app/agents/inventory_agent.py` (`StockPulseAgent`: audits 4 regional depots across Medical Kits, Clean Water, MRE Food, and Generators; computes `hours_to_depletion` and multi-hub split allocations). |
| **4. Determine safe delivery routes** | `app/agents/routing_agent.py` (`PathFinderAgent.find_safe_route` & `reroute_impacted_vehicles`: hazard-weighted A* avoiding `BLOCKED` corridors and executing two-stage `TRANSIT_TO_HUB` -> `EN_ROUTE` dispatch). |
| **5. Autonomously coordinate relief orders** | `app/agents/coordinator_agent.py` (`SwarmCommandAgent`: orchestrates consensus, resolves conflicts via `StrategicDirective` JSON with `google-genai` + deterministic fallback, and reassigns stranded cargo). |

---

## API Endpoints

All `/api/*` endpoints isolate state per caller via the `X-Session-ID` header.

| Method | Path | Description |
| :--- | :--- | :--- |
| `GET` | `/` | Serves the Obsidian & Champagne Command Center UI (`static/index.html`) |
| `GET` | `/health` | Cloud Run readiness probe returning `{"status": "healthy", "agents": 4, ...}` |
| `GET` | `/api/state` | Returns full `WorldState` snapshot for the caller's session |
| `POST` | `/api/swarm/step` | Advances simulation by 1 autonomous multi-agent consensus tick |
| `POST` | `/api/simulate/event` | Triggers `cyclone`, `hospital_sos` (`sos`), `fleet_breakdown` (`breakdown`), `live_weather`, or `reset` |
| `POST` | `/api/simulate/live-weather` | Polls Open-Meteo wind & precipitation for regional warehouse coordinates |
| `POST` | `/api/dispatch/manual` | Dispatches an operator supply order with atomic rollback if blocked |
| `POST` | `/api/inventory/adjust` | Manually restocks or injects shortages at any regional depot |

---

## Local Development & Verification

```bash
python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Optional: enable live Gemini 2.5 Flash structured directives
export GEMINI_API_KEY="your-gemini-api-key"

# Run full unit & integration test suite
pytest -v

# Start the Command Center locally
uvicorn app.main:app --host 0.0.0.0 --port 8080
```

---

## Google Cloud Run Deployment

```bash
gcloud run deploy reliefswarm-logistics \
  --source . \
  --platform managed \
  --region us-central1 \
  --allow-unauthenticated \
  --port 8080 \
  --set-env-vars GEMINI_API_KEY=your-gemini-api-key
```
