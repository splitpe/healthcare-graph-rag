"""Orchestrates Steps 1-6: load -> chunk -> resolve/extract -> embed -> index -> persist."""
from __future__ import annotations

import logging
import time
from collections import defaultdict

import numpy as np

from ..config import settings
from ..index.graph import PropertyGraph
from ..index.hybrid import KnowledgeBase
from ..index.store import get_store
from ..index.vector import VectorIndex
from .chunking import Chunk, chunk_document
from .embeddings import get_embedder
from .entities import EntityResolver
from .extract import Triple, extract_triples
from .loader import load_documents

log = logging.getLogger(__name__)


def _community_summary(graph: PropertyGraph, cid: int, members: list[str]) -> str:
    mset = set(members)
    edges = [t for t in graph.edges.values() if t.head in mset and t.tail in mset]
    edges.sort(key=lambda t: -t.weight)
    facts = "; ".join(f"{graph.name(t.head)} {t.relation.lower().replace('_', ' ')} {graph.name(t.tail)}" for t in edges[:6])
    names = ", ".join(sorted(graph.name(m) for m in members)[:12])
    return f"Community {cid}: entities [{names}]. Key relations: {facts}."


def _build_indexes(resolver, graph, chunks):
    emb = get_embedder()
    ent_ids = [n for n in graph.nodes]
    ent_txt = []
    for n in ent_ids:
        e = resolver.get(n)
        rel = "; ".join(f"{graph.name(t.head)} {t.relation} {graph.name(t.tail)}"
                        for t in (graph.edges[x] for x in graph.adj[n][:4]))
        ent_txt.append(f"{e.description if e else n} {rel}")
    comm = graph.community_members()
    summaries = {f"COMM:{c}": _community_summary(graph, c, m) for c, m in comm.items()}
    vectors = {
        "entity": (ent_ids, emb.encode(ent_txt)),
        "community": (list(summaries), emb.encode(list(summaries.values()))),
        "chunk": ([c.chunk_id for c in chunks], emb.encode([c.text for c in chunks])),
    }
    return vectors, summaries


def _make_indexes(vectors):
    idx = {}
    for name, (ids, mat) in vectors.items():
        vi = VectorIndex(mat.shape[1] if len(mat) else settings.embedding_dim)
        vi.build(ids, mat)
        idx[name] = vi
    return idx


def ingest(use_llm: bool = False, persist: bool = True) -> KnowledgeBase:
    t0 = time.perf_counter()
    resolver = EntityResolver()
    docs = load_documents()
    chunks: list[Chunk] = [c for d in docs for c in chunk_document(d, resolver)]
    triples: list[Triple] = extract_triples(chunks, resolver, use_llm=use_llm)
    graph = PropertyGraph.build(resolver, triples)
    vectors, summaries = _build_indexes(resolver, graph, chunks)
    kb = KnowledgeBase(resolver, graph, chunks, _make_indexes(vectors), summaries)
    if persist:
        get_store().save_snapshot(settings.hospital_tenant_id, graph.to_json(),
                                  [c.__dict__ for c in chunks], vectors)
    log.info("Ingested %d docs, %d chunks, %d triples, %d nodes in %.2fs", len(docs), len(chunks),
             len(triples), len(graph.nodes), time.perf_counter() - t0)
    return kb


_kb: KnowledgeBase | None = None


def get_kb(rebuild: bool = False) -> KnowledgeBase:
    global _kb
    if _kb is None or rebuild:
        _kb = ingest()
    return _kb
