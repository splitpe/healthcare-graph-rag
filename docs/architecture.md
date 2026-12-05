# Architecture
```mermaid
flowchart LR
  subgraph Ingestion[Steps 1-6]
    B[(Azure Blob / local docs)] --> L[loader PDF/DOCX/FHIR] --> C[entity-aware chunking 500/50] --> E[canonical entity resolver + tiktoken]
    E --> T[triple extraction temp 0.1] --> G[property graph]
    C --> V[HNSW: entity / community / chunk embeddings]
    G --> CS[(Cosmos DB, pk hospital_tenant_id)]
  end
  Q[Query] --> RT[Red Team guard] --> SC{Semantic cache Redis 0.94}
  SC -- hit --> TEL
  SC -- miss --> SRE[SRE gate: hops / model route / breaker] --> MCP[MCP: terminology + cosmos-graph] --> HY[RRF k=60 seeds + 1-3 hop traversal + top-15 prune]
  HY --> SYN[CO-STAR synthesis temp 0.0] --> VER[citation_verifier] -- unsupported --> SYN
  VER --> FIN[PHI scrub] --> TEL[Observability trace]
  TEL --> SREM[SRE monitor] -- alert --> RCA[RCA subgraph -> markdown]
```
LangGraph nodes: guard, cache_lookup, retrieve, synthesize, verify (cycle back to synthesize), finalize, serve_cached, telemetry.
