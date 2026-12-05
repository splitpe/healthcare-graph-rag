"""Agent 2 - SRE Agent: continuous health-check + circuit-breaker.

Monitors P95 latency, in-flight concurrency, LLM HTTP 429s, Cosmos RU/s throttling and MCP
timeouts. Automatically: throttles max_hops (3 -> 1), routes to the fallback model, and opens
a circuit breaker (served as grounded retrieval-only responses). Alerts trigger the RCA agent."""
from __future__ import annotations

import asyncio
import logging
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from ..config import settings
from ..index.store import get_store

log = logging.getLogger(__name__)
NORMAL, DEGRADED, OPEN, HALF_OPEN = "NORMAL", "DEGRADED", "OPEN", "HALF_OPEN"


@dataclass
class Chaos:
    """Fault injection for SRE/RCA drills (never enabled by default)."""
    latency_ms: int = 0
    llm_429_prob: float = 0.0
    mcp_timeout: bool = False


@dataclass
class Gate:
    state: str
    max_hops: int
    route: str            # primary | fallback
    short_circuit: bool   # serve degraded (no-LLM) response
    reason: str = ""


class SREAgent:
    WINDOW_S = 30
    MIN_SAMPLES = 20
    INFLIGHT_DEGRADE = 120
    INFLIGHT_OPEN = 400
    COOLDOWN_S = 10

    def __init__(self):
        self._l = threading.RLock()
        self.state = NORMAL
        self.samples: deque = deque(maxlen=2000)       # (ts, latency_ms, ok, cache_hit)
        self.events_429: deque = deque(maxlen=500)
        self.events_ru: deque = deque(maxlen=500)
        self.events_mcp: deque = deque(maxlen=500)
        self.inflight = 0
        self.peak_inflight = 0
        self.opened_at = 0.0
        self.last_eval = 0.0
        self.last_alert: dict[str, float] = {}
        self.transitions: list[dict] = []
        self.on_alert: Callable[[dict], None] | None = None
        self.chaos = Chaos()
        self.requested_max_hops = settings.max_hops

    # ---- in-flight gauge ------------------------------------------------------------
    def begin(self) -> None:
        with self._l:
            self.inflight += 1
            self.peak_inflight = max(self.peak_inflight, self.inflight)

    def end(self) -> None:
        with self._l:
            self.inflight = max(0, self.inflight - 1)

    # ---- signals ----------------------------------------------------------------------
    def observe(self, latency_ms: float, ok: bool, cache_hit: bool) -> None:
        with self._l:
            self.samples.append((time.time(), latency_ms, ok, cache_hit))
        self.evaluate()

    def record_rate_limit(self) -> None:
        self.events_429.append(time.time()); self.evaluate(force=True)

    def record_ru_throttle(self) -> None:
        self.events_ru.append(time.time()); self.evaluate(force=True)

    def record_mcp_timeout(self) -> None:
        self.events_mcp.append(time.time()); self.evaluate(force=True)

    # ---- derived metrics -----------------------------------------------------------------
    def _recent(self, seconds: float | None = None):
        cut = time.time() - (seconds or self.WINDOW_S)
        return [s for s in self.samples if s[0] >= cut]

    @staticmethod
    def _p(xs: list[float], q: float) -> float:
        if not xs:
            return 0.0
        xs = sorted(xs)
        return xs[min(len(xs) - 1, int(q * len(xs)))]

    def p95(self) -> float:
        return self._p([s[1] for s in self._recent() if not s[3]], 0.95)

    def error_rate(self) -> float:
        r = self._recent()
        return (sum(1 for s in r if not s[2]) / len(r)) if r else 0.0

    def _count(self, dq: deque, seconds: float = 30) -> int:
        cut = time.time() - seconds
        return sum(1 for t in dq if t >= cut)

    # ---- state machine ---------------------------------------------------------------------
    def evaluate(self, force: bool = False) -> None:
        now = time.time()
        with self._l:
            if not force and now - self.last_eval < 0.5:
                return
            self.last_eval = now
            n = len([s for s in self._recent() if not s[3]])
            p95 = self.p95()
            err = self.error_rate()
            n429, nru, nmcp = self._count(self.events_429), self._count(self.events_ru), self._count(self.events_mcp)
            thr = settings.p95_threshold_ms
            overload = n >= self.MIN_SAMPLES and (p95 > thr * 1.6 or err > 0.2)
            strained = (n >= self.MIN_SAMPLES and p95 > thr * 0.8) or self.inflight > self.INFLIGHT_DEGRADE \
                or n429 >= 3 or nru >= 3 or nmcp >= 3
            hard = overload or self.inflight > self.INFLIGHT_OPEN or n429 >= 10
            prev = self.state
            if self.state == OPEN:
                if now - self.opened_at >= self.COOLDOWN_S and not hard:
                    self.state = HALF_OPEN
            elif self.state == HALF_OPEN:
                self.state = OPEN if hard else (DEGRADED if strained else NORMAL)
                if self.state == OPEN:
                    self.opened_at = now
            elif hard:
                self.state, self.opened_at = OPEN, now
            elif strained:
                self.state = DEGRADED
            elif self.state == DEGRADED and not strained and self.inflight < self.INFLIGHT_DEGRADE // 2:
                self.state = NORMAL
            if self.state != prev:
                self._transition(prev, self.state, dict(p95_ms=round(p95, 1), error_rate=round(err, 3),
                                                        inflight=self.inflight, n429=n429, ru_throttles=nru, mcp_timeouts=nmcp))

    def _transition(self, prev: str, new: str, metrics: dict) -> None:
        ev = {"incident_id": f"INC-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex[:4]}", "ts": time.time(),
              "hospital_tenant_id": settings.hospital_tenant_id, "from": prev, "to": new, "metrics": metrics,
              "actions": self.actions(new)}
        self.transitions.append(ev)
        get_store().put_incident(ev)
        log.warning("SRE %s -> %s %s", prev, new, metrics)
        if new in (DEGRADED, OPEN) and self.on_alert:
            kind = new
            if time.time() - self.last_alert.get(kind, 0) > 20:
                self.last_alert[kind] = time.time()
                try:
                    self.on_alert(ev)
                except Exception:  # noqa: BLE001
                    log.exception("alert hook failed")

    def actions(self, state: str) -> list[str]:
        return {NORMAL: ["restore max_hops, primary model, close breaker"],
                DEGRADED: ["throttle max_hops to 1", "route synthesis to fallback model"],
                OPEN: ["circuit breaker OPEN: serve grounded retrieval-only responses", "max_hops=1"],
                HALF_OPEN: ["probing: admit limited traffic"]}[state]

    # ---- per-request gate ---------------------------------------------------------------------
    def gate(self, requested_hops: int | None = None) -> Gate:
        self.evaluate()
        hops = requested_hops or self.requested_max_hops
        st = self.state
        if st == NORMAL:
            return Gate(st, hops, "primary", False)
        if st == DEGRADED:
            return Gate(st, 1, "fallback", False, "latency/load/429 pressure")
        if st == HALF_OPEN:
            return Gate(st, 1, "fallback", self.inflight > 4, "probing")
        return Gate(st, 1, "fallback", True, "circuit breaker open")

    def status(self) -> dict:
        with self._l:
            return {"state": self.state, "p95_ms": round(self.p95(), 1), "error_rate": round(self.error_rate(), 4),
                    "inflight": self.inflight, "peak_inflight": self.peak_inflight,
                    "llm_429_30s": self._count(self.events_429), "ru_throttle_30s": self._count(self.events_ru),
                    "mcp_timeouts_30s": self._count(self.events_mcp),
                    "effective_max_hops": 1 if self.state != NORMAL else self.requested_max_hops,
                    "model_route": "primary" if self.state == NORMAL else "fallback",
                    "transitions": self.transitions[-20:], "chaos": self.chaos.__dict__}

    def reset(self) -> None:
        with self._l:
            self.__init__()

    async def run_loop(self) -> None:
        while True:
            await asyncio.sleep(1.0)
            self.evaluate(force=True)


sre = SREAgent()
