"""Step 4: dense embeddings. BAAI/bge-base-en-v1.5 when available, otherwise an
offline signed-hashing embedder (uni+bi-grams) so the platform runs anywhere."""
from __future__ import annotations

import hashlib
import re
from functools import lru_cache

import numpy as np

from ..config import settings

BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "
_WORD = re.compile(r"[a-z0-9][a-z0-9\-\.]*")
_STOP = {"the", "a", "an", "of", "is", "are", "to", "and", "in", "for", "with", "what", "which", "that", "does", "do", "be", "by", "on", "as", "if"}


class HashEmbedder:
    name = "hash"

    def __init__(self, dim: int):
        self.dim = dim

    def _vec(self, text: str) -> np.ndarray:
        v = np.zeros(self.dim, dtype=np.float32)
        toks = [t for t in _WORD.findall(text.lower()) if t not in _STOP]
        feats = toks + [f"{a}_{b}" for a, b in zip(toks, toks[1:])]
        for f in feats:
            h = int.from_bytes(hashlib.blake2b(f.encode(), digest_size=8).digest(), "little")
            v[h % self.dim] += 1.0 if (h >> 63) & 1 else -1.0
        n = np.linalg.norm(v)
        return v / n if n else v

    def encode(self, texts: list[str], is_query: bool = False) -> np.ndarray:
        return np.vstack([self._vec(t) for t in texts]) if texts else np.zeros((0, self.dim), np.float32)


class BGEEmbedder:
    name = "bge"

    def __init__(self, model: str):
        from sentence_transformers import SentenceTransformer
        self.model = SentenceTransformer(model)
        self.dim = self.model.get_sentence_embedding_dimension()

    def encode(self, texts: list[str], is_query: bool = False) -> np.ndarray:
        if is_query:
            texts = [BGE_QUERY_PREFIX + t for t in texts]
        return np.asarray(self.model.encode(texts, normalize_embeddings=True), dtype=np.float32)


@lru_cache(maxsize=1)
def get_embedder():
    if settings.embedding_backend == "bge":
        try:
            return BGEEmbedder(settings.embedding_model)
        except Exception as e:  # noqa: BLE001
            import logging
            logging.getLogger(__name__).warning("BGE unavailable (%s); using hash embedder", e)
    return HashEmbedder(settings.embedding_dim)
