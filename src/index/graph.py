"""Step 5 (a): adjacency property graph (Entity -> Typed Edge -> Entity) with 1-3 hop
traversal, per-seed top-K edge pruning and centrality."""
from __future__ import annotations

import math
from collections import defaultdict, deque
from dataclasses import dataclass, field

from ..ingestion.entities import EntityResolver
from ..ingestion.extract import Triple

HOP_DECAY = 0.8


@dataclass
class ScoredEdge:
    triple: Triple
    hop: int
    score: float


class PropertyGraph:
    def __init__(self, resolver: EntityResolver):
        self.resolver = resolver
        self.edges: dict[str, Triple] = {}                 # edge_id -> triple
        self.adj: dict[str, list[str]] = defaultdict(list)  # node -> edge_ids (both directions)
        self.communities: dict[str, int] = {}
        self._pr: dict[str, float] = {}

    # ---- construction ------------------------------------------------------------
    def add(self, t: Triple) -> None:
        if t.edge_id in self.edges:
            return
        self.edges[t.edge_id] = t
        self.adj[t.head].append(t.edge_id)
        self.adj[t.tail].append(t.edge_id)
        self._pr = {}

    @classmethod
    def build(cls, resolver: EntityResolver, triples: list[Triple]) -> "PropertyGraph":
        g = cls(resolver)
        for t in triples:
            g.add(t)
        g.detect_communities()
        return g

    @property
    def nodes(self) -> list[str]:
        return sorted(self.adj)

    def other(self, t: Triple, node: str) -> str:
        return t.tail if t.head == node else t.head

    def name(self, nid: str) -> str:
        e = self.resolver.get(nid)
        return e.name if e else nid

    def ntype(self, nid: str) -> str:
        e = self.resolver.get(nid)
        return e.type if e else nid.split(":")[0]

    def degree(self, nid: str) -> int:
        return len(self.adj.get(nid, ()))

    # ---- centrality ---------------------------------------------------------------
    def pagerank(self, d: float = 0.85, iters: int = 30) -> dict[str, float]:
        if self._pr:
            return self._pr
        nodes = self.nodes
        if not nodes:
            return {}
        pr = {n: 1 / len(nodes) for n in nodes}
        for _ in range(iters):
            new = {}
            for n in nodes:
                s = 0.0
                for eid in self.adj[n]:
                    m = self.other(self.edges[eid], n)
                    s += pr[m] / max(1, self.degree(m))
                new[n] = (1 - d) / len(nodes) + d * s
            pr = new
        self._pr = pr
        return pr

    # ---- communities (deterministic label propagation) ------------------------------
    def detect_communities(self, iters: int = 10) -> None:
        label = {n: i for i, n in enumerate(self.nodes)}
        for _ in range(iters):
            changed = False
            for n in self.nodes:
                votes: dict[int, float] = defaultdict(float)
                for eid in self.adj[n]:
                    t = self.edges[eid]
                    votes[label[self.other(t, n)]] += t.weight
                if votes:
                    best = max(sorted(votes), key=lambda k: (votes[k], -k))
                    if best != label[n]:
                        label[n] = best; changed = True
            if not changed:
                break
        remap = {l: i for i, l in enumerate(sorted(set(label.values())))}
        self.communities = {n: remap[l] for n, l in label.items()}

    def community_members(self) -> dict[int, list[str]]:
        out: dict[int, list[str]] = defaultdict(list)
        for n, c in self.communities.items():
            out[c].append(n)
        return out

    # ---- traversal ------------------------------------------------------------------
    def expand(self, seed: str, max_hops: int) -> list[ScoredEdge]:
        """All edges reachable from seed within max_hops (BFS), scored by weight * hop decay."""
        max_hops = max(1, min(3, max_hops))
        seen_nodes = {seed}
        seen_edges: dict[str, ScoredEdge] = {}
        q = deque([(seed, 0)])
        while q:
            node, h = q.popleft()
            if h >= max_hops:
                continue
            for eid in self.adj.get(node, ()):
                t = self.edges[eid]
                if eid not in seen_edges:
                    seen_edges[eid] = ScoredEdge(t, h + 1, t.weight * (HOP_DECAY ** h))
                nxt = self.other(t, node)
                if nxt not in seen_nodes:
                    seen_nodes.add(nxt)
                    q.append((nxt, h + 1))
        return list(seen_edges.values())

    def subgraph(self, seeds: list[str], max_hops: int, top_k: int) -> tuple[list[ScoredEdge], int]:
        """Per-seed top-K pruning. Returns (pruned_edges, unpruned_edge_count_with_duplicates)."""
        kept: dict[str, ScoredEdge] = {}
        raw = 0
        for s in seeds:
            exp = self.expand(s, max_hops)
            raw += len(exp)
            exp.sort(key=lambda e: (-e.score, e.hop, e.triple.edge_id))
            for e in exp[:top_k]:
                cur = kept.get(e.triple.edge_id)
                if cur is None or e.score > cur.score:
                    kept[e.triple.edge_id] = e
        out = sorted(kept.values(), key=lambda e: (e.hop, -e.score, e.triple.edge_id))
        return out, raw

    def neighbors(self, node: str) -> list[dict]:
        res = []
        for eid in self.adj.get(node, ()):
            t = self.edges[eid]
            res.append({"edge_id": eid, "relation": t.relation, "direction": "out" if t.head == node else "in",
                        "node": self.other(t, node), "name": self.name(self.other(t, node)), "weight": t.weight})
        return res

    # ---- (de)serialisation ---------------------------------------------------------------
    def to_json(self) -> dict:
        return {"edges": [t.to_json() for t in self.edges.values()],
                "communities": self.communities}

    def viz(self) -> dict:
        pr = self.pagerank()
        return {
            "nodes": [{"id": n, "name": self.name(n), "type": self.ntype(n), "community": self.communities.get(n, 0),
                       "degree": self.degree(n), "pagerank": round(pr.get(n, 0), 5)} for n in self.nodes],
            "links": [{"source": t.head, "target": t.tail, "relation": t.relation, "weight": round(t.weight, 3),
                       "id": t.edge_id, "doc_id": t.doc_id} for t in self.edges.values()],
        }
