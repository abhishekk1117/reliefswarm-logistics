"""Multi-user LRU session store and sliding-window rate limiter for Cloud Run."""

from __future__ import annotations

import re
import threading
import time
from collections import OrderedDict, deque

from app.config import Settings
from app.state import SimulationEngine

SESSION_ID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{4,64}$")


class SessionStore:
    """Thread-safe LRU session manager isolating SimulationEngine instances per user tab."""

    def __init__(
        self,
        settings: Settings,
        max_sessions: int = 200,
        ttl_seconds: float = 3600.0,
    ) -> None:
        self.settings = settings
        self.max_sessions = max_sessions
        self.ttl_seconds = ttl_seconds
        self._lock = threading.Lock()
        self._sessions: OrderedDict[str, tuple[float, SimulationEngine]] = OrderedDict()

    @staticmethod
    def sanitize_session_id(raw_id: str | None) -> str:
        """Validate X-Session-ID or fall back to 'default'."""
        if raw_id and SESSION_ID_PATTERN.match(raw_id):
            return raw_id
        return "default"

    def get(self, raw_session_id: str | None = None) -> SimulationEngine:
        """Return an existing session engine or create a fresh isolated instance."""
        sid = self.sanitize_session_id(raw_session_id)
        now = time.monotonic()
        with self._lock:
            # Evict expired sessions
            expired = [k for k, (ts, _) in self._sessions.items() if now - ts > self.ttl_seconds]
            for k in expired:
                del self._sessions[k]

            if sid in self._sessions:
                _, engine = self._sessions.pop(sid)
                self._sessions[sid] = (now, engine)
                return engine

            if len(self._sessions) >= self.max_sessions:
                self._sessions.popitem(last=False)

            engine = SimulationEngine(session_id=sid, settings=self.settings)
            self._sessions[sid] = (now, engine)
            return engine

    def active_count(self) -> int:
        with self._lock:
            return len(self._sessions)


class SlidingWindowRateLimiter:
    """In-memory per-IP rate limiter protecting mutation and Gemini endpoints."""

    def __init__(self, max_requests: int = 45, window_seconds: float = 10.0) -> None:
        self.max_requests = max_requests
        self.window_seconds = window_seconds
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        """Return True if the caller is within quota, False if rate-limited."""
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            dq = self._buckets.setdefault(key, deque())
            while dq and dq[0] < cutoff:
                dq.popleft()
            if len(dq) >= self.max_requests:
                return False
            dq.append(now)
            return True
