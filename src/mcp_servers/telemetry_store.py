"""mcp-telemetry-store: incident & metric querying (Cosmos DB / Azure Monitor backed)."""
from __future__ import annotations

import statistics

from mcp.server.fastmcp import FastMCP

from ..index.store import get_store

mcp = FastMCP("mcp-telemetry-store")


@mcp.tool()
def query_metrics(limit: int = 100, tenant: str = "", only_errors: bool = False) -> dict:
    """Return the most recent structured query traces."""
    items = get_store().telemetry(tenant or None, limit * 3 if only_errors else limit)
    if only_errors:
        items = [i for i in items if i.get("status") != "ok" or i.get("faithfulness", 1) < 0.95][-limit:]
    return {"count": len(items), "traces": items}


@mcp.tool()
def query_incidents(limit: int = 50) -> dict:
    """Return recent SRE incidents / alerts."""
    return {"incidents": get_store().incidents(limit)}


@mcp.tool()
def latency_summary(window: int = 200) -> dict:
    """P50/P95/P99 end-to-end latency over the last N traces."""
    xs = sorted(t["latency_ms"] for t in get_store().telemetry(None, window) if "latency_ms" in t)
    if not xs:
        return {"n": 0}
    q = lambda p: xs[min(len(xs) - 1, int(p * len(xs)))]
    return {"n": len(xs), "p50": q(0.5), "p95": q(0.95), "p99": q(0.99), "mean": round(statistics.fmean(xs), 2)}


if __name__ == "__main__":
    mcp.run()
