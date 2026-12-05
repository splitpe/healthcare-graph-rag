"""Step 5 (b): HNSW vector index (hnswlib) with exact numpy fallback.
Three granularities are held in separate indexes: entity / community / chunk."""
from __future__ import annotations

import numpy as np

try:
    import hnswlib
except Exception:  # pragma: no cover
    hnswlib = None


class VectorIndex:
    def __init__(self, dim: int, ef: int = 64, M: int = 16):
        self.dim, self.ef, self.M = dim, ef, M
        self.ids: list[str] = []
        self.vecs = np.zeros((0, dim), np.float32)
        self._h = None

    def build(self, ids: list[str], vecs: np.ndarray) -> None:
        self.ids, self.vecs = list(ids), np.asarray(vecs, np.float32).reshape(len(ids), self.dim)
        if hnswlib and len(ids):
            self._h = hnswlib.Index(space="cosine", dim=self.dim)
            self._h.init_index(max_elements=max(len(ids), 16), ef_construction=200, M=self.M)
            self._h.add_items(self.vecs, np.arange(len(ids)))
            self._h.set_ef(self.ef)

    def search(self, q: np.ndarray, k: int = 5) -> list[tuple[str, float]]:
        if not self.ids:
            return []
        k = min(k, len(self.ids))
        q = np.asarray(q, np.float32).reshape(-1)
        if self._h is not None:
            labels, dists = self._h.knn_query(q, k=k)
            return [(self.ids[int(i)], float(1 - d)) for i, d in zip(labels[0], dists[0])]
        sims = self.vecs @ q / (np.linalg.norm(self.vecs, axis=1) * (np.linalg.norm(q) or 1) + 1e-9)
        top = np.argsort(-sims)[:k]
        return [(self.ids[i], float(sims[i])) for i in top]
