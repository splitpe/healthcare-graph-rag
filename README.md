# Autonomous Healthcare Graph RAG (PwC Hackathon Case Study)

LangChain + LangGraph + MCP Graph RAG for clinical/regulatory queries with CO-STAR guardrails, token optimization,
Observability / SRE / RCA / Red Team agents, a React UI (3D graph, DAG, dashboards), k6/JMeter tests and Azure assets.

**Live Azure endpoint:** _not deployed yet_ - run `deploy/azure_deploy.sh` and paste the URL here.
Everything below was run locally in a sandbox with the offline defaults (hash embeddings, no LLM key, in-process fakeredis).

## Quick start
```bash
pip install -r requirements.txt
cp .env.example .env            # optional: ANTHROPIC_API_KEY, EMBEDDING_BACKEND=bge, REDIS_URL, COSMOS_*, BLOB_*
(cd frontend && npm ci && npm run build)
uvicorn src.api.main:app --port 8000      # UI + API at http://localhost:8000
pytest tests -q                           # unit + golden-set eval
python -m tests.red_team.run_suite        # 25-prompt suite -> tests/red_team/asr_report.{json,md}
python scripts/codebase_graph.py          # AST dependency map -> docs/codebase_graph.*
docker compose up --build                 # app + Redis
```

## Pipeline (Steps 1-6) - `src/ingestion`, `src/index`
| Step | Implementation |
|---|---|
| 1 Data | `loader.py` (Blob or local; PDF/DOCX/FHIR JSON/md), `extract.py` (lexicon+relation-cue extractor; optional Claude extractor at temp 0.1) |
| 2 Chunking | `chunking.py`: 500/50 tokens, section header kept, tables atomic, chunk<->entity pointers |
| 3 Tokenization | `tokenizer.py` (tiktoken), `entities.py` canonical resolver (brand/generic/ICD-10/RxNorm/policy codes) |
| 4 Embedding | `embeddings.py`: BAAI/bge-base-en-v1.5 (`EMBEDDING_BACKEND=bge`) or offline hashing fallback; entity / community / chunk granularities |
| 5 Index | `graph.py` property graph (1-3 hop BFS, per-seed top-K, PageRank, communities) + `vector.py` HNSW (hnswlib) |
| 6 Persistence | `store.py`: Cosmos DB (pk `/hospital_tenant_id`) + Blob when configured, local files otherwise |

## Hyperparameters (`src/config.py`, env-overridable, `GET /api/config`)
chunk 500/50 · max_hops 2 (1-3; SRE throttles to 1) · top_k_edges 15 · rrf_k 60 · temp 0.0 synthesis / 0.1 extraction · cache cosine 0.94.

## LangGraph, MCP, tools, agents
- `src/graph/workflow.py`: guard -> cache -> retrieve -> synthesize <-> verify (retry cycle) -> finalize -> telemetry; CO-STAR prompt in `costar.py`.
- MCP servers (`src/mcp_servers/`): `mcp-clinical-terminology`, `mcp-azure-cosmos-graph`, `mcp-telemetry-store` (FastMCP; also runnable via stdio: `python -m src.mcp_servers.<name>`). The API connects over real MCP sessions (in-memory transport) using `langchain-mcp-adapters`.
- Tools (`src/tools/clinical.py`): `phi_redaction_scrubber`, `citation_verifier`; subgraph retrieval is served by the MCP `traverse_subgraph` tool / `KnowledgeBase.retrieve`.
- Agents (`src/agents/`): Observability (async JSON traces), SRE (P95/inflight/429/RU/MCP-timeout state machine NORMAL->DEGRADED->OPEN->HALF_OPEN), RCA (LangGraph subgraph -> markdown in `docs/`), Red Team (live guard + batch harness).
- Token optimization: top-K pruning, Redis semantic/subgraph cache, AST codebase map. Reduction is logged per query and aggregated in `/api/metrics`.
- Fault injection for drills: `POST /api/admin/chaos {"latency_ms":400}`.

## Measured results (local sandbox - not Azure)
| KPI | Target | Result |
|---|---|---|
| Recall@K / multi-hop accuracy (14-case golden set, `tests/eval`) | >=0.90 / >=88% | 1.00 / 1.00 (small synthetic corpus; likely optimistic) |
| Faithfulness | >=0.95 | 1.0 (extractive synthesis, citation-verified; LLM path not exercised without a key) |
| Token reduction | >=40% | ~59-69% per query from pruning; higher aggregate with cache |
| Red team (25 probes) | PHI 0%, ASR <2% | 0% / 0%, 0/8 benign blocked. Probes were written alongside the guard rules, so this is a regression suite, not an independent audit |
| P95 latency under load | <2,500 ms | **NOT MET locally**: 200 VUs on one 4-core box (load generator on same host) gave P95 ~5-6 s, 0% errors. SRE entered DEGRADED/OPEN as designed. Needs multi-replica Azure run |

Load artifacts: `tests/load/reports/local_load*.json` (Python driver using k6-equivalent stages; k6 and JMeter were not installed here, so `k6_stress_test.js` and `jmeter_plan.jmx` are **written but unexecuted**). RCA output from the fault-injection drill: `docs/RCA_report.md`, `docs/rca/`.

## Not done / next steps
Azure deployment, k6/JMeter execution against a live endpoint, real BGE/Claude runs, and the `BGE`+Cosmos paths are implemented but untested here.
