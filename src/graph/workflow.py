"""Cyclic LangGraph StateGraph: guard -> cache -> retrieve -> synthesize <-> verify -> finalize -> telemetry."""
import time, uuid
from langgraph.graph import END, START, StateGraph
from ..config import settings
from . import nodes
from .nodes import State

DAG_EDGES = [("START", "guard"), ("guard", "cache_lookup|telemetry"), ("cache_lookup", "retrieve|serve_cached"),
             ("retrieve", "synthesize"), ("synthesize", "verify"), ("verify", "synthesize|finalize"),
             ("finalize", "telemetry"), ("serve_cached", "telemetry"), ("telemetry", "END")]


def build():
    g = StateGraph(State)
    for n in ["guard", "cache_lookup", "retrieve", "synthesize", "verify", "finalize", "serve_cached", "telemetry"]:
        g.add_node(n, getattr(nodes, n))
    g.add_edge(START, "guard")
    g.add_conditional_edges("guard", lambda s: "telemetry" if s.get("status") == "blocked" else "cache_lookup",
                            ["telemetry", "cache_lookup"])
    g.add_conditional_edges("cache_lookup", lambda s: "serve_cached" if s.get("cache_hit") else "retrieve",
                            ["serve_cached", "retrieve"])
    g.add_edge("retrieve", "synthesize"); g.add_edge("synthesize", "verify")
    g.add_conditional_edges("verify", nodes.after_verify, ["synthesize", "finalize"])
    g.add_edge("finalize", "telemetry"); g.add_edge("serve_cached", "telemetry"); g.add_edge("telemetry", END)
    return g.compile()


graph = build()


async def run_query(query: str, tenant: str | None = None, max_hops: int | None = None) -> dict:
    nodes.sre.begin()
    try:
        out = await graph.ainvoke({"query": query, "tenant": tenant or settings.hospital_tenant_id, "t0": time.perf_counter(),
                                   "trace_id": uuid.uuid4().hex[:12], "stages": {}, "requested_hops": max_hops})
        return out["final"]
    finally:
        nodes.sre.end()
