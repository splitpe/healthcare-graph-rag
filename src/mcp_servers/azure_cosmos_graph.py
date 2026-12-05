"""mcp-azure-cosmos-graph: subgraph traversal over the property graph persisted in Cosmos DB
(Gremlin-style neighbours + a small Cypher subset)."""
from __future__ import annotations

import re

from mcp.server.fastmcp import FastMCP

from ..config import settings

mcp = FastMCP("mcp-azure-cosmos-graph")


def _kb():
    from ..ingestion.pipeline import get_kb
    return get_kb()


def _edge_json(kb, e) -> dict:
    t = e.triple
    return {"edge_id": t.edge_id, "head": t.head, "head_name": kb.graph.name(t.head), "relation": t.relation,
            "tail": t.tail, "tail_name": kb.graph.name(t.tail), "weight": round(t.weight, 3), "hop": e.hop,
            "score": round(e.score, 4), "doc_id": t.doc_id, "provenance": t.provenance, "text": t.text}


@mcp.tool()
def traverse_subgraph(seed_entities: list[str], max_hops: int = 2, top_k_edges: int = 15,
                      hospital_tenant_id: str = "") -> dict:
    """Traverse 1-3 hops from seed entity ids, pruning to the top-K highest-weight edges per seed."""
    kb = _kb()
    seeds = [s for s in seed_entities if s in kb.graph.adj]
    edges, raw = kb.graph.subgraph(seeds, max_hops, top_k_edges)
    return {"seeds": seeds, "max_hops": max_hops, "raw_edge_count": raw,
            "edges": [_edge_json(kb, e) for e in edges],
            "partition": hospital_tenant_id or settings.hospital_tenant_id}


@mcp.tool()
def get_neighbors(entity_id: str) -> dict:
    """Gremlin-style g.V(id).bothE(): typed adjacent edges for one node."""
    return {"entity_id": entity_id, "neighbors": _kb().graph.neighbors(entity_id)}


_CYPHER = re.compile(r"MATCH\s*\(\s*(?:\w+)?\s*(?:\{\s*id\s*:\s*'([^']+)'\s*\}|:\s*'([^']+)')\s*\)\s*-\s*\[\s*\w*\s*(?::\s*(\w+))?\s*(?:\*\s*(\d)?\s*(?:\.\.\s*(\d))?)?\s*\]\s*-\s*>?\s*\(\s*\w*\s*\)\s*RETURN", re.I)


@mcp.tool()
def run_cypher(query: str) -> dict:
    """Supported subset: MATCH (a {id:'DRUG:warfarin'})-[r:REL*1..2]-(b) RETURN b"""
    m = _CYPHER.search(query)
    if not m:
        return {"error": "unsupported Cypher; expected MATCH (a {id:'X'})-[r:REL*1..N]-(b) RETURN b"}
    nid, rel, hi = m.group(1) or m.group(2), m.group(3), int(m.group(5) or m.group(4) or 1)
    kb = _kb()
    es = [e for e in kb.graph.expand(nid, hi) if not rel or e.triple.relation == rel.upper()]
    return {"rows": [_edge_json(kb, e) for e in es][:50]}


if __name__ == "__main__":
    mcp.run()
