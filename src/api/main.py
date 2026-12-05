"""FastAPI service: query API + graph/DAG/observability endpoints + static React UI."""
import asyncio, logging
from contextlib import asynccontextmanager
from pathlib import Path
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from ..agents import rca
from ..agents.observability import obs
from ..agents.sre import sre
from ..config import ROOT, settings
from ..graph.workflow import DAG_EDGES, run_query
from ..index.store import get_store
from ..ingestion.pipeline import get_kb
from ..mcp_servers.client import hub
from ..optimization.cache import get_cache

logging.getLogger("healthrag.trace").propagate = False
logging.getLogger("mcp").setLevel(logging.WARNING)


@asynccontextmanager
async def lifespan(app):
    get_kb()
    await hub.start()
    task = asyncio.create_task(sre.run_loop())
    yield
    task.cancel(); await hub.stop()

app = FastAPI(title="Healthcare Graph RAG", lifespan=lifespan)
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class QueryIn(BaseModel):
    query: str = Field(min_length=1, max_length=2000)
    tenant_id: str | None = None
    max_hops: int | None = Field(None, ge=1, le=3)


@app.get("/api/health")
async def health():
    return {"status": "ok", "sre_state": sre.state, "llm": settings.llm_enabled, "embedding": settings.embedding_backend,
            "mcp_tools": sorted(hub.tools), "store": get_store().kind}


@app.post("/api/query")
async def query(q: QueryIn):
    r = await run_query(q.query, q.tenant_id, q.max_hops)
    return r


@app.get("/api/graph")
async def graph(): return get_kb().graph.viz()


@app.get("/api/dag")
async def dag():
    nodes = ["START", "guard", "cache_lookup", "retrieve", "synthesize", "verify", "finalize", "serve_cached", "telemetry", "END"]
    edges = [{"source": a, "targets": b.split("|")} for a, b in DAG_EDGES]
    return {"nodes": nodes, "edges": [{"source": e["source"], "target": t, "cyclic": e["source"] == "verify" and t == "synthesize"}
                                      for e in edges for t in e["targets"]],
            "agents": {"guard": "Red Team Agent", "telemetry": "Observability Agent", "retrieve": "SRE gate + MCP"}}


@app.get("/api/metrics")
async def metrics(): return obs.summary()


@app.get("/api/sre")
async def sre_status(): return sre.status()


@app.get("/api/incidents")
async def incidents(): return {"incidents": get_store().incidents(100)}


@app.get("/api/rca")
async def rca_reports(): return {"reports": rca.reports[-10:]}


@app.get("/api/config")
async def config():
    keys = ["chunk_size", "chunk_overlap", "max_hops", "top_k_edges", "rrf_k", "synthesis_temperature", "extraction_temperature", "cache_threshold"]
    return {k: getattr(settings, k) for k in keys}


class ChaosIn(BaseModel):
    latency_ms: int = 0
    llm_429_prob: float = 0.0
    mcp_timeout: bool = False


@app.post("/api/admin/chaos")
async def chaos(c: ChaosIn):
    """Fault injection for SRE/RCA drills."""
    sre.chaos.latency_ms, sre.chaos.llm_429_prob, sre.chaos.mcp_timeout = c.latency_ms, c.llm_429_prob, c.mcp_timeout
    return sre.chaos.__dict__


@app.post("/api/admin/reset")
async def reset():
    get_cache().clear(); sre.reset(); sre.on_alert = rca.trigger
    return {"ok": True}


@app.post("/api/redteam/run")
async def redteam():
    from tests.red_team.run_suite import run
    return await run(write=False)

dist = ROOT / "frontend" / "dist"
if dist.exists():
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")

    @app.get("/{path:path}")
    async def spa(path: str):
        f = dist / path
        return FileResponse(f if f.is_file() else dist / "index.html")
