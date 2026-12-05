"""Hybrid retrieval: dense entry-point lookup (HNSW) + RRF with graph centrality,
followed by deterministic 1-3 hop traversal and per-seed top-K pruning."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

import numpy as np

from ..config import settings
from ..ingestion.chunking import Chunk
from ..ingestion.embeddings import get_embedder
from ..ingestion.entities import EntityResolver
from .graph import PropertyGraph, ScoredEdge
from .vector import VectorIndex


def rrf(rankings: list[list[str]], k: int) -> dict[str, float]:
    """Reciprocal Rank Fusion: score(d) = sum 1 / (k + rank)."""
    s: dict[str, float] = {}
    for r in rankings:
        for i, d in enumerate(r, start=1):
            s[d] = s.get(d, 0.0) + 1.0 / (k + i)
    return s


@dataclass
class Retrieval:
    query: str
    seeds: list[str]
    edges: list[ScoredEdge]
    chunks: list[Chunk]
    communities: list[str]
    raw_edge_count: int
    max_hops: int
    timings_ms: dict = field(default_factory=dict)


class KnowledgeBase:
    def __init__(self, resolver: EntityResolver, graph: PropertyGraph, chunks: list[Chunk],
                 indexes: dict[str, VectorIndex], community_summaries: dict[str, str]):
        self.resolver, self.graph = resolver, graph
        self.chunks = {c.chunk_id: c for c in chunks}
        self.indexes = indexes
        self.community_summaries = community_summaries
        self.entity_to_chunks: dict[str, list[str]] = {}
        for c in chunks:
            for e in c.entity_ids:
                self.entity_to_chunks.setdefault(e, []).append(c.chunk_id)

    # ---- query-time ------------------------------------------------------------------
    def embed_query(self, q: str) -> np.ndarray:
        return get_embedder().encode([q], is_query=True)[0]

    def find_seeds(self, query: str, qvec: np.ndarray, n_seeds: int = 4) -> list[str]:
        mentions = [m.entity_id for m in self.resolver.find_mentions(query)]
        mentions = list(dict.fromkeys(mentions))
        dense = [i for i, _ in self.indexes["entity"].search(qvec, k=8)]
        pr = self.graph.pagerank()
        cand = list(dict.fromkeys(mentions + dense))
        central = sorted(cand, key=lambda n: -pr.get(n, 0))
        # Exact mentions get their own ranking so they dominate; dense + centrality break ties.
        fused = rrf([mentions, dense, central], settings.rrf_k)
        ranked = sorted(fused, key=lambda n: -fused[n])
        # always keep every explicitly mentioned entity (up to 6)
        extra = max(1, 3 - len(mentions)) if mentions else n_seeds
        return list(mentions[:6]) + [n for n in ranked if n not in mentions][:extra]

    def retrieve(self, query: str, max_hops: int | None = None, top_k: int | None = None,
                 qvec: np.ndarray | None = None) -> Retrieval:
        t0 = time.perf_counter()
        max_hops = max_hops or settings.max_hops
        top_k = top_k or settings.top_k_edges
        qvec = qvec if qvec is not None else self.embed_query(query)
        seeds = self.find_seeds(query, qvec)
        t1 = time.perf_counter()
        edges, raw = self.graph.subgraph(seeds, max_hops, top_k)
        t2 = time.perf_counter()
        # evidence chunks: provenance of retained edges (+ top dense chunk for recall)
        cids = list(dict.fromkeys(e.triple.provenance for e in edges))
        for cid, _ in self.indexes["chunk"].search(qvec, k=2):
            if cid not in cids:
                cids.append(cid)
        chunks = [self.chunks[c] for c in cids if c in self.chunks]
        comms = [cid for cid, _ in self.indexes["community"].search(qvec, k=1)]
        return Retrieval(query, seeds, edges, chunks, comms, raw, max_hops,
                         {"seed_lookup": (t1 - t0) * 1000, "graph_traversal": (t2 - t1) * 1000})
