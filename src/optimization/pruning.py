"""Token optimization #1: subgraph pruning & top-K edge filtering.

`build_context` renders only the pruned, de-duplicated triples (each with its single
supporting sentence). `build_baseline_context` renders what a naive graph-RAG would
inject: every un-pruned edge within the hop radius plus every full parent chunk of
every seed entity. The ratio gives the logged token reduction %."""
from __future__ import annotations

from ..index.hybrid import KnowledgeBase, Retrieval
from ..ingestion import tokenizer


def build_context(kb: KnowledgeBase, r: Retrieval) -> str:
    lines, seen = [], set()
    for e in r.edges:
        t = e.triple
        key = (t.head, t.relation, t.tail)
        if key in seen:
            continue
        seen.add(key)
        fact = f"{kb.graph.name(t.head)} -{t.relation}-> {kb.graph.name(t.tail)}"
        sup = f" | \"{t.text}\"" if t.text else ""
        lines.append(f"[Source: {t.doc_id} | {t.edge_id}] (hop {e.hop}) {fact}{sup}")
    return "\n".join(lines)


def build_baseline_context(kb: KnowledgeBase, r: Retrieval) -> str:
    parts: list[str] = []
    for s in r.seeds:
        for e in kb.graph.expand(s, r.max_hops):          # unpruned, duplicates across seeds kept
            t = e.triple
            parts.append(f"[Source: {t.doc_id} | {t.edge_id}] {kb.graph.name(t.head)} -{t.relation}-> {kb.graph.name(t.tail)} | \"{t.text}\"")
    cids = list(dict.fromkeys(c for s in r.seeds for c in kb.entity_to_chunks.get(s, [])))
    parts += [kb.chunks[c].text for c in cids]
    return "\n".join(parts)


def token_report(kb: KnowledgeBase, r: Retrieval, context: str) -> dict:
    base = tokenizer.count_tokens(build_baseline_context(kb, r))
    opt = tokenizer.count_tokens(context)
    return {"baseline_tokens": base, "optimized_tokens": opt,
            "reduction_pct": round(100 * (1 - opt / base), 2) if base else 0.0,
            "edges_raw": r.raw_edge_count, "edges_kept": len(r.edges)}
