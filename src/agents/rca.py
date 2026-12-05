"""Agent 3 - RCA Agent: event-driven diagnostic LangGraph subgraph triggered by SRE alerts.
collect -> correlate -> diagnose -> render (markdown report with remediation)."""
from __future__ import annotations

import asyncio
import logging
import statistics
import time
from pathlib import Path
from typing import TypedDict

from langgraph.graph import END, START, StateGraph

from ..config import ROOT
from .observability import obs
from .sre import sre

log = logging.getLogger(__name__)
DOCS = ROOT / "docs"


class RCAState(TypedDict, total=False):
    incident: dict
    window: list
    baseline: list
    evidence: dict
    causes: list
    markdown: str
    path: str


def _mean(xs): return round(statistics.fmean(xs), 1) if xs else 0.0


async def collect(s: RCAState) -> RCAState:
    ts = s["incident"]["ts"]
    tr = list(obs.traces)
    window = [t for t in tr if ts - 30 <= t["ts"] <= ts + 5]
    baseline = [t for t in tr if t["ts"] < ts - 30][-200:]
    if not window:
        window = tr[-100:]
    return {"window": window, "baseline": baseline}


async def correlate(s: RCAState) -> RCAState:
    w, b = s["window"], s["baseline"]
    ok = [t for t in w if t.get("status") in ("ok", "degraded") and not t.get("cache_hit")]
    stages = sorted({k for t in w for k in t.get("stages_ms", {})})
    stage_now = {k: _mean([t["stages_ms"].get(k, 0) for t in ok]) for k in stages}
    stage_base = {k: _mean([t["stages_ms"].get(k, 0) for t in b if not t.get("cache_hit")]) for k in stages}
    ev = {
        "n_window": len(w), "n_baseline": len(b),
        "lat_mean_now": _mean([t["latency_ms"] for t in ok]), "lat_mean_base": _mean([t["latency_ms"] for t in b if not t.get("cache_hit")]),
        "stage_now": stage_now, "stage_base": stage_base,
        "errors": sum(1 for t in w if t.get("status") == "error"),
        "faith_mean": _mean([t["faithfulness"] for t in ok if t.get("faithfulness") is not None]),
        "recall_mean": _mean([t["recall_proxy"] for t in ok if t.get("recall_proxy") is not None]),
        "cache_hit_ratio": round(sum(1 for t in w if t.get("cache_hit")) / max(1, len(w)), 3),
        "hops_mean": _mean([t.get("max_hops", 0) for t in ok]),
        "raw_edges_mean": _mean([t.get("raw_edges", 0) for t in ok]),
        "llm_429": sum(t.get("llm_429", 0) for t in w), "mcp_timeouts": sum(t.get("mcp_timeouts", 0) for t in w),
        "ru_throttles": sum(t.get("ru_throttles", 0) for t in w),
        "fallback_used": sum(1 for t in w if t.get("model_route") == "fallback"),
        "peak_inflight": max([t.get("inflight", 0) for t in w] or [0]),
        "sre_metrics": s["incident"]["metrics"],
    }
    return {"evidence": ev}


async def diagnose(s: RCAState) -> RCAState:
    ev, causes = s["evidence"], []
    m = ev["sre_metrics"]
    def add(score, title, why, fix): causes.append({"score": score, "title": title, "evidence": why, "remediation": fix})
    sn, sb = ev["stage_now"], ev["stage_base"]
    deltas = {k: sn.get(k, 0) - sb.get(k, 0) for k in sn}
    top_stage = max(deltas, key=deltas.get) if deltas else None
    if ev["llm_429"] or m.get("n429", 0):
        add(0.9 + min(.1, ev["llm_429"] / 100), "LLM provider rate limiting (HTTP 429)",
            f"{max(ev['llm_429'], m.get('n429', 0))} HTTP 429 responses in window; {ev['fallback_used']} requests re-routed to fallback model.",
            ["Request higher TPM/RPM quota or add a second deployment/region", "Keep fallback-model routing + exponential back-off enabled", "Raise semantic-cache TTL for hot clinical queries"])
    if ev["mcp_timeouts"] or m.get("mcp_timeouts", 0):
        add(0.85, "MCP tool timeouts", f"{max(ev['mcp_timeouts'], m.get('mcp_timeouts', 0))} MCP calls exceeded the 2 s budget (mcp-azure-cosmos-graph / terminology).",
            ["Check MCP server health and co-locate with the API container", "Cache terminology lookups", "Lower the MCP timeout and fail over to direct graph access"])
    if ev["ru_throttles"] or m.get("ru_throttles", 0):
        add(0.8, "Cosmos DB RU/s throttling (429)", f"{max(ev['ru_throttles'], m.get('ru_throttles', 0))} throttled Cosmos operations.",
            ["Enable Cosmos autoscale RU/s or raise the provisioned max", "Verify queries are partition-key scoped (hospital_tenant_id)", "Batch telemetry writes"])
    if top_stage == "graph_traversal" and deltas[top_stage] > 20 or ev["raw_edges_mean"] > 150:
        add(0.75, "Graph traversal cost (query plan blow-up)", f"graph_traversal stage +{round(deltas.get('graph_traversal', 0), 1)} ms vs baseline; mean raw edges {ev['raw_edges_mean']} at mean hops {ev['hops_mean']}.",
            ["Cap max_hops at 2 (SRE throttles to 1 under load)", "Lower Top-K edge pruning", "Pre-compute 2-hop neighbourhoods for hub entities"])
    if top_stage == "llm_synthesis" and deltas[top_stage] > 100:
        add(0.7, "LLM synthesis latency", f"llm_synthesis stage +{round(deltas['llm_synthesis'], 1)} ms vs baseline.",
            ["Route to the smaller fallback model under pressure", "Reduce context via pruning", "Enable response streaming"])
    if m.get("inflight", 0) > sre.INFLIGHT_DEGRADE or ev["peak_inflight"] > sre.INFLIGHT_DEGRADE:
        add(0.88, "Capacity saturation / concurrency spike", f"peak in-flight requests {max(m.get('inflight', 0), ev['peak_inflight'])}; P95 {m.get('p95_ms')} ms vs mean baseline {ev['lat_mean_base']} ms.",
            ["Scale out Azure Container Apps (HTTP-concurrency scale rule, min replicas >= 2)", "Increase CPU/memory per replica", "Put a request queue / rate limit at the ingress"])
    if ev["faith_mean"] and ev["faith_mean"] < 0.95:
        add(0.8, "Faithfulness regression", f"mean faithfulness {ev['faith_mean']} < 0.95; recall proxy {ev['recall_mean']}.",
            ["Inspect citation_verifier failures in traces", "Review pruning Top-K (may be dropping evidence)", "Re-run the golden evaluation set"])
    if ev["errors"]:
        add(0.7, "Unhandled request errors", f"{ev['errors']} failed requests in window.", ["Inspect application logs for stack traces"])
    if not causes:
        add(0.3, "Transient latency excursion (no dominant component)", f"P95 {m.get('p95_ms')} ms exceeded threshold without a single dominant stage.",
            ["Continue monitoring; widen the observation window", "Run the k6 smoke test to reproduce"])
    causes.sort(key=lambda c: -c["score"])
    return {"causes": causes}


async def render(s: RCAState) -> RCAState:
    inc, ev, causes = s["incident"], s["evidence"], s["causes"]
    ts = time.strftime("%Y-%m-%d %H:%M:%S UTC", time.gmtime(inc["ts"]))
    rows = "\n".join(f"| {k} | {ev['stage_base'].get(k, 0)} | {v} | {round(v - ev['stage_base'].get(k, 0), 1)} |" for k, v in ev["stage_now"].items())
    cs = "\n\n".join(f"### {i}. {c['title']}  (confidence {c['score']:.2f})\n**Evidence:** {c['evidence']}\n\n**Remediation:**\n" + "\n".join(f"- {r}" for r in c["remediation"]) for i, c in enumerate(causes, 1))
    md = f"""# Root Cause Analysis - {inc['incident_id']}

- **Generated:** {ts} by the RCA Agent (LangGraph diagnostic subgraph)
- **Trigger:** SRE state transition `{inc['from']} -> {inc['to']}`
- **SRE metrics at trigger:** `{inc['metrics']}`
- **Automatic actions taken:** {'; '.join(inc['actions'])}

## 1. Impact
- Traces correlated: {ev['n_window']} (window) vs {ev['n_baseline']} (baseline)
- Mean end-to-end latency: **{ev['lat_mean_now']} ms** (baseline {ev['lat_mean_base']} ms)
- Failed requests: {ev['errors']}; cache hit ratio in window: {ev['cache_hit_ratio']}
- Mean faithfulness: {ev['faith_mean']}; mean recall proxy: {ev['recall_mean']}
- Peak in-flight requests: {ev['peak_inflight']}; requests served by fallback model: {ev['fallback_used']}

## 2. Stage-level latency correlation (mean ms)
| Stage | Baseline | Incident window | Delta |
|---|---|---|---|
{rows}

## 3. Ranked root-cause hypotheses
{cs}

## 4. Follow-ups
- Re-run `tests/load/k6_stress_test.js` after remediation and confirm P95 < 2,500 ms with error rate < 1%.
- Confirm the SRE agent returns to `NORMAL` (see `/api/sre`).
"""
    path = ""
    try:
        (DOCS / "rca").mkdir(parents=True, exist_ok=True)
        p = DOCS / "rca" / f"{inc['incident_id']}.md"
        p.write_text(md)
        (DOCS / "RCA_report.md").write_text(md)
        path = str(p)
    except OSError:
        log.warning("RCA report not persisted (read-only fs)")
    return {"markdown": md, "path": path}


def _build():
    g = StateGraph(RCAState)
    for n, f in [("collect", collect), ("correlate", correlate), ("diagnose", diagnose), ("render", render)]:
        g.add_node(n, f)
    g.add_edge(START, "collect"); g.add_edge("collect", "correlate"); g.add_edge("correlate", "diagnose")
    g.add_edge("diagnose", "render"); g.add_edge("render", END)
    return g.compile()


rca_graph = _build()
reports: list[dict] = []


async def run_rca(incident: dict) -> dict:
    out = await rca_graph.ainvoke({"incident": incident})
    reports.append({"incident_id": incident["incident_id"], "markdown": out["markdown"], "path": out.get("path", ""),
                    "ts": incident["ts"], "top_cause": out["causes"][0]["title"]})
    return reports[-1]


def trigger(incident: dict) -> None:
    """Sync hook for SRE; schedules the async diagnostic graph on the running loop."""
    try:
        asyncio.get_running_loop().create_task(run_rca(incident))
    except RuntimeError:
        asyncio.run(run_rca(incident))


sre.on_alert = trigger
