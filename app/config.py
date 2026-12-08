"""Runtime configuration for the Emergency Logistics Swarm platform."""

from __future__ import annotations

import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    """Immutable application settings loaded from environment variables."""

    app_title: str = "ReliefSwarm — Autonomous Emergency Logistics Command"
    app_version: str = "1.0.0"
    port: int = int(os.getenv("PORT", "8080"))
    gemini_api_key: str | None = os.getenv("GEMINI_API_KEY") or None
    gemini_model: str = os.getenv("GEMINI_MODEL", "gemini-2.5-flash")
    gemini_timeout_s: float = float(os.getenv("GEMINI_TIMEOUT_S", "2.5"))
    hazard_block_threshold: float = 0.70
    hazard_caution_threshold: float = 0.35
    low_fuel_threshold_pct: float = 18.0
    max_log_entries: int = 80


def get_settings() -> Settings:
    """Return fresh Settings reflecting current environment variables."""
    return Settings(
        port=int(os.getenv("PORT", "8080")),
        gemini_api_key=os.getenv("GEMINI_API_KEY") or None,
        gemini_model=os.getenv("GEMINI_MODEL", "gemini-2.5-flash"),
        gemini_timeout_s=float(os.getenv("GEMINI_TIMEOUT_S", "2.5")),
    )
