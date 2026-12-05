"""Agent 1 - Observability Agent: asynchronous post-execution telemetry node.

Streams a structured JSON trace per query (stage latency, token burn, cache hit, rolling
faithfulness / recall) to the telemetry store (Cosmos DB / Azure Monitor via stdout JSON logs)."""
from __future__ import annotations

import asyncio
import json
import logging
import threading
import time
from collections import deque

from ..config import settings
from ..index.store import get_store
from ..optimization.cache import get_cache
from ..optimization.token_metrics import ledger
from .sre import sre

trace_log = logging.getLogger("healthrag.trace")


class Observability:
    def __init__(self):
        self._l = threading.Lock()
        self.traces: deque = deque(maxlen=3000)
        self.started = time.time()
        self.total = 0
        self.errors = 0

    async def emit(self, trace: dict) -> None:
        """Fire-and-forget from the graph's terminal node."""
        asyncio.get_running_loop().create_task(asyncio.to_thread(self._write, trace))

    def _write(self, trace: dict) -> None:
        with self._l:
            self.traces.append(trace)
            self.total += 1
            self.errors += 0 if trace.get("status") in ("ok", "blocked", "degraded") else 1
        get_store().put_telemetry(trace)
        trace_log.info(json.dumps(trace, default=str))

    @staticmethod
    def _pct(xs: list[float], q: float) -> float:
        xs = sorted(xs)
        return round(xs[min(len(xs) - 1, int(q * len(xs)))], 2) if xs else 0.0

    def summary(self, window: int = 500) -> dict:
        with self._l:
            tr = list(self.traces)[-window:]
        answered = [t for t in tr if t.get("status") in ("ok", "degraded")]
        miss = [t for t in answered if not t.get("cache_hit")]
        hit = [t for t in answered if t.get("cache_hit")]
        lat = [t["latency_ms"] for t in miss]
        stage_names = sorted({k for t in tr for k in t.get("stages_ms", {})})
        stages = {s: round(sum(t["stages_ms"].get(s, 0) for t in miss) / max(1, len(miss)), 2) for s in stage_names}
        faith = [t["faithfulness"] for t in answered if t.get("faithfulness") is not None and not t.get("cache_hit")]
        recall = [t["recall_proxy"] for t in answered if t.get("recall_proxy") is not None]
        cache = get_cache().stats()
        tok = ledger.summary()
        dur = max(1e-6, time.time() - self.started)
        return {
            "total_queries": self.total, "qps": round(self.total / dur, 2),
            "latency_ms": {"p50": self._pct(lat, .5), "p95": self._pct(lat, .95), "p99": self._pct(lat, .99),
                           "cache_hit_p95": self._pct([t["latency_ms"] for t in hit], .95)},
            "stage_mean_ms": stages, "cache": cache, "tokens": tok,
            "faithfulness_rolling": round(sum(faith) / len(faith), 4) if faith else None,
            "recall_proxy_rolling": round(sum(recall) / len(recall), 4) if recall else None,
            "blocked": sum(1 for t in tr if t.get("status") == "blocked"),
            "degraded": sum(1 for t in tr if t.get("status") == "degraded"),
            "error_rate": round(self.errors / self.total, 4) if self.total else 0.0,
            "sre": sre.status(),
            "kpis": self.kpis(lat, [t["latency_ms"] for t in hit], faith, recall, tok, cache),
        }

    def kpis(self, lat, hit_lat, faith, recall, tok, cache) -> list[dict]:
        p95 = self._pct(lat, .95)
        f = round(sum(faith) / len(faith), 4) if faith else None
        r = round(sum(recall) / len(recall), 4) if recall else None
        def st(ok): return "n/a" if ok is None else ("pass" if ok else "fail")
        return [
            {"kpi": "Context Recall@K (online proxy)", "target": ">= 0.90", "value": r, "status": st(None if r is None else r >= .9)},
            {"kpi": "Groundedness / Faithfulness", "target": ">= 0.95", "value": f, "status": st(None if f is None else f >= .95)},
            {"kpi": "P95 latency (ms)", "target": "< 2500", "value": p95 or None, "status": st(None if not lat else p95 < settings.p95_threshold_ms)},
            {"kpi": "P95 on cache hit (ms)", "target": "< 400", "value": self._pct(hit_lat, .95) or None,
             "status": st(None if not hit_lat else self._pct(hit_lat, .95) < settings.cache_hit_p95_ms)},
            {"kpi": "Token reduction %", "target": ">= 40", "value": tok["reduction_pct"] if tok["queries"] else None,
             "status": st(None if not tok["queries"] else tok["reduction_pct"] >= 40)},
        ]


obs = Observability()
