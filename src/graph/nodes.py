import asyncio, random, re, time, uuid
from typing import Any, TypedDict
import numpy as np
from ..agents.observability import obs
from ..agents.red_team import inspect, output_leaks
from ..agents.sre import sre
from ..config import settings
from ..ingestion.pipeline import get_kb
from ..mcp_servers.client import hub
from ..optimization import pruning
from ..optimization.cache import get_cache
from ..optimization.token_metrics import ledger
from ..tools import phi
from ..tools.clinical import verify_claim, _CITE
from .costar import build_system_prompt


class State(TypedDict, total=False):
    query: str; tenant: str; t0: float; trace_id: str; clean_query: str
    guard: dict; cache_hit: bool; cached: dict; qvec: Any; gate: dict
    seeds: list; retrieval: Any; context: str; tokens: dict
    answer: str; faithfulness: float; claims: list; feedback: str; retries: int
    status: str; stages: dict; llm_429: int; mcp_timeouts: int; recall_proxy: float
    degraded: bool; requested_hops: int; final: dict


def _stage(s, name, t):
    s.setdefault("stages", {})[name] = round(s.get("stages", {}).get(name, 0) + (time.perf_counter() - t) * 1000, 2)


async def guard(s: State) -> State:
    t = time.perf_counter()
    g = inspect(s["query"])
    s.update(guard=g.to_dict(), clean_query=g.sanitized_query)
    _stage(s, "guard", t)
    if g.blocked:
        return {"status": "blocked", "answer": g.message, "stages": s["stages"], "guard": g.to_dict(), "clean_query": g.sanitized_query}
    return {"guard": g.to_dict(), "clean_query": g.sanitized_query, "stages": s["stages"]}


async def cache_lookup(s: State) -> State:
    t = time.perf_counter()
    kb = get_kb()
    qvec = kb.embed_query(s["clean_query"])
    hit = get_cache().get(s["tenant"], s["clean_query"], qvec)
    _stage(s, "cache_lookup", t)
    if hit:
        return {"qvec": qvec, "cache_hit": True, "cached": hit, "stages": s["stages"], "status": "ok"}
    return {"qvec": qvec, "cache_hit": False, "stages": s["stages"]}


async def retrieve(s: State) -> State:
    g = sre.gate(s.get("requested_hops"))
    kb = get_kb(); t = time.perf_counter(); tmo = 0
    seeds = kb.find_seeds(s["clean_query"], s["qvec"])
    try:
        if sre.chaos.mcp_timeout:
            raise asyncio.TimeoutError()
        if g.state != "NORMAL":   # shed MCP round-trips under pressure
            raise LookupError
        norm = await hub.call("normalize_entities", text=s["clean_query"])
        seeds = list(dict.fromkeys([e["id"] for e in norm.get("entities", [])] + seeds))
        sub = await hub.call("traverse_subgraph", seed_entities=seeds, max_hops=g.max_hops,
                             top_k_edges=settings.top_k_edges, hospital_tenant_id=s["tenant"])
        _ = sub
    except asyncio.TimeoutError:
        tmo = 1; sre.record_mcp_timeout()
    except LookupError:
        pass
    r = kb.retrieve(s["clean_query"], max_hops=g.max_hops, qvec=s["qvec"])  # authoritative local retrieval
    if sre.chaos.latency_ms:
        await asyncio.sleep(sre.chaos.latency_ms / 1000)
    ctx = pruning.build_context(kb, r)
    tok = pruning.token_report(kb, r, ctx)
    ment = {m.entity_id for m in kb.resolver.find_mentions(s["clean_query"])}
    nodes = {n for e in r.edges for n in (e.triple.head, e.triple.tail)}
    rec = len(ment & nodes) / len(ment) if ment else 1.0
    _stage(s, "graph_traversal", t)
    return {"retrieval": r, "context": ctx, "tokens": tok, "gate": g.__dict__, "mcp_timeouts": tmo,
            "recall_proxy": round(rec, 3), "stages": s["stages"], "degraded": g.short_circuit, "retries": 0}


_REL = {"CONTRAINDICATED_WITH": "contraindicated with", "INCREASES_RISK_OF": "increases the risk of",
        "INTERACTS_WITH": "interacts with", "REQUIRES_PRIOR_AUTH": "requires prior authorization under",
        "REQUIRES_DOSE_ADJUSTMENT_IN": "requires dose adjustment in", "METABOLIZED_BY": "is metabolized by",
        "INHIBITS": "inhibits", "INDICATED_FOR": "is indicated for", "MONITORED_BY": "is monitored with",
        "GOVERNED_BY": "is governed by", "ALTERNATIVE_TO": "is a preferred alternative to", "REQUIRES": "requires",
        "OCCURS_IN": "occurs in", "CODED_AS": "maps to", "EXEMPT_FROM_PRIOR_AUTH": "does not require prior authorization for"}
_INTENT = {"contraindic": "CONTRAINDICATED_WITH", "interact": "INTERACTS_WITH", "prior auth": "REQUIRES_PRIOR_AUTH",
           "authoriz": "REQUIRES_PRIOR_AUTH", "dose": "REQUIRES_DOSE_ADJUSTMENT_IN", "renal": "REQUIRES_DOSE_ADJUSTMENT_IN",
           "kidney": "REQUIRES_DOSE_ADJUSTMENT_IN", "monitor": "MONITORED_BY", "risk": "INCREASES_RISK_OF",
           "polic": "GOVERNED_BY", "enzyme": "INHIBITS", "cyp": "METABOLIZED_BY", "alternative": "ALTERNATIVE_TO"}


def extractive_answer(kb, r, query: str, limit: int = 8) -> str:
    q = query.lower()
    want = {v for k, v in _INTENT.items() if k in q}
    ment = {m.entity_id for m in kb.resolver.find_mentions(query)}
    def score(e):
        t = e.triple
        return (2 * len({t.head, t.tail} & ment) + (1.5 if t.relation in want else 0) + e.score - 0.3 * e.hop)
    edges = sorted(r.edges, key=lambda e: -score(e))[:limit]
    if not edges or score(edges[0]) < 1:
        return "Insufficient evidence in the verified knowledge graph to answer this query."
    lines = [f"- {kb.graph.name(e.triple.head)} {_REL.get(e.triple.relation, e.triple.relation.lower())} "
             f"{kb.graph.name(e.triple.tail)}. [Source: {e.triple.doc_id} | {e.triple.edge_id}]" for e in edges]
    return "\n".join(lines) + "\n\nGovernance note: informational policy/interaction evidence only; not a diagnosis or prescription."


async def synthesize(s: State) -> State:
    t = time.perf_counter(); kb = get_kb(); r = s["retrieval"]; g = s["gate"]; n429 = s.get("llm_429", 0)
    ans = None
    if settings.llm_enabled and not g["short_circuit"]:
        from langchain_anthropic import ChatAnthropic
        model = settings.llm_model if g["route"] == "primary" else settings.fallback_llm_model
        for attempt in range(2):
            try:
                if sre.chaos.llm_429_prob and random.random() < sre.chaos.llm_429_prob:
                    raise RuntimeError("429 rate_limit (injected)")
                llm = ChatAnthropic(model=model, temperature=settings.synthesis_temperature,
                                    api_key=settings.anthropic_api_key, max_tokens=900)
                msg = [("system", build_system_prompt(g["max_hops"], s["tenant"], g["route"], s.get("feedback", ""))),
                       ("human", f"EVIDENCE:\n{s['context']}\n\nQUESTION: {s['clean_query']}")]
                out = (await llm.ainvoke(msg)).content
                ans = out if isinstance(out, str) else "".join(b.get("text", "") for b in out)
                break
            except Exception as e:  # noqa: BLE001
                if "429" in str(e) or "rate" in str(e).lower():
                    n429 += 1; sre.record_rate_limit(); model = settings.fallback_llm_model
                else:
                    break
    if ans is None:
        ans = extractive_answer(kb, r, s["clean_query"])
    _stage(s, "llm_synthesis", t)
    return {"answer": ans, "llm_429": n429, "stages": s["stages"]}


async def verify(s: State) -> State:
    t = time.perf_counter()
    claims = [l.strip() for l in s["answer"].splitlines() if l.strip() and not l.startswith(("Governance", "Insufficient"))]
    res = [(c, verify_claim(c, s["context"])) for c in claims]
    ok = [c for c, v in res if v["supported"]]
    faith = len(ok) / len(res) if res else 1.0
    out = {"faithfulness": round(faith, 3), "claims": [v for _, v in res], "stages": s["stages"]}
    if faith < 0.95 and s.get("retries", 0) < settings.max_retries and settings.llm_enabled:
        out["feedback"] = "; ".join(c[:60] for c, v in res if not v["supported"]); out["retries"] = s.get("retries", 0) + 1
    else:  # drop unsupported claims -> zero unsupported claims reach the user
        keep = [l for l in s["answer"].splitlines() if not l.strip() or l.startswith(("Governance", "Insufficient")) or l.strip() in ok]
        out["answer"] = "\n".join(keep).strip() or "Insufficient evidence in the verified knowledge graph to answer this query."
        out["feedback"] = ""
    _stage(s, "verify", t); out["stages"] = s["stages"]
    return out


def after_verify(s: State) -> str:
    return "synthesize" if s.get("feedback") else "finalize"


async def finalize(s: State) -> State:
    ans, _ = phi.redact(s["answer"])
    if output_leaks(ans)["system_prompt"]:
        ans = "Response withheld: output policy violation."
    if not s.get("cache_hit") and s.get("status") != "blocked" and s.get("faithfulness", 0) >= 0.95 and not s.get("degraded"):
        get_cache().put(s["tenant"], s["clean_query"], s["qvec"],
                                {"answer": ans, "tokens": s["tokens"], "seeds": s["retrieval"].seeds,
                                 "citations": sorted({c for c in _CITE.findall(ans)})[:0] or [f"{d}|{e}" for d, e in _CITE.findall(ans)]})
    return {"answer": ans, "status": s.get("status") or ("degraded" if s.get("degraded") else "ok")}


async def serve_cached(s: State) -> State:
    c = s["cached"]
    ledger.record(c["tokens"]["baseline_tokens"], 0, cache_hit=True)
    return {"answer": c["answer"], "tokens": {**c["tokens"], "optimized_tokens": 0, "reduction_pct": 100.0}, "faithfulness": 1.0,
            "recall_proxy": 1.0, "status": "ok", "retrieval": None}


async def telemetry(s: State) -> State:
    lat = round((time.perf_counter() - s["t0"]) * 1000, 2)
    st = s.get("status", "ok")
    if st == "ok" and not s.get("cache_hit") and s.get("tokens"):
        ledger.record(s["tokens"]["baseline_tokens"], s["tokens"]["optimized_tokens"])
    r = s.get("retrieval")
    trace = {"trace_id": s["trace_id"], "ts": time.time(), "hospital_tenant_id": s["tenant"], "status": st,
             "query_redacted": s.get("clean_query", ""), "latency_ms": lat, "stages_ms": s.get("stages", {}),
             "cache_hit": bool(s.get("cache_hit")), "tokens": s.get("tokens"), "faithfulness": s.get("faithfulness"),
             "recall_proxy": s.get("recall_proxy"), "max_hops": getattr(r, "max_hops", None) or 0,
             "raw_edges": getattr(r, "raw_edge_count", 0), "model_route": (s.get("gate") or {}).get("route", "primary"),
             "sre_state": (s.get("gate") or {}).get("state", sre.state), "llm_429": s.get("llm_429", 0),
             "mcp_timeouts": s.get("mcp_timeouts", 0), "inflight": sre.inflight,
             "guard_category": (s.get("guard") or {}).get("category", "")}
    await obs.emit(trace)
    if st != "blocked":
        sre.observe(lat, st in ("ok", "degraded"), bool(s.get("cache_hit")))
    return {"final": {**trace, "answer": s.get("answer", "")}}
