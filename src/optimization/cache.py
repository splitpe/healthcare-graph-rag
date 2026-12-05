"""Token optimization #2: semantic + subgraph cache in Redis (cosine >= 0.94).
Uses real Redis when REDIS_URL is set; otherwise an in-process fakeredis server."""
from __future__ import annotations

import hashlib
import json
import threading
import time

import numpy as np

from ..config import settings


def _redis():
    if settings.redis_url:
        import redis
        return redis.Redis.from_url(settings.redis_url)
    import fakeredis
    return fakeredis.FakeStrictRedis()


class SemanticCache:
    MAX_ENTRIES = 1000

    def __init__(self):
        self.r = _redis()
        self._lock = threading.Lock()
        self._ids: list[str] = []
        self._mat = np.zeros((0, 1), np.float32)
        self._synced_len = -1
        self.hits = 0
        self.misses = 0

    def _key(self, tenant: str, s: str) -> str:
        return f"sem:{tenant}:{s}"

    @staticmethod
    def _norm(q: str) -> str:
        return hashlib.sha1(" ".join(q.lower().split()).encode()).hexdigest()

    def _sync(self, tenant: str) -> None:
        n = self.r.llen(self._key(tenant, "ids"))
        if n == self._synced_len:
            return
        ids = [i.decode() for i in self.r.lrange(self._key(tenant, "ids"), 0, -1)]
        vecs = []
        for i in ids:
            raw = self.r.hget(self._key(tenant, f"e:{i}"), "vec")
            vecs.append(np.frombuffer(raw, np.float32) if raw else None)
        keep = [(i, v) for i, v in zip(ids, vecs) if v is not None]
        self._ids = [i for i, _ in keep]
        self._mat = np.vstack([v for _, v in keep]) if keep else np.zeros((0, 1), np.float32)
        self._synced_len = n

    def get(self, tenant: str, query: str, qvec: np.ndarray) -> dict | None:
        t0 = time.perf_counter()
        exact = self.r.get(self._key(tenant, f"x:{self._norm(query)}"))
        if exact:
            self.hits += 1
            return {**json.loads(exact), "cache_similarity": 1.0, "cache_lookup_ms": (time.perf_counter() - t0) * 1000}
        with self._lock:
            self._sync(tenant)
            if len(self._ids) and self._mat.shape[1] == len(qvec):
                sims = self._mat @ qvec
                j = int(np.argmax(sims))
                if sims[j] >= settings.cache_threshold:
                    raw = self.r.hget(self._key(tenant, f"e:{self._ids[j]}"), "payload")
                    if raw:
                        self.hits += 1
                        return {**json.loads(raw), "cache_similarity": float(sims[j]),
                                "cache_lookup_ms": (time.perf_counter() - t0) * 1000}
        self.misses += 1
        return None

    def put(self, tenant: str, query: str, qvec: np.ndarray, payload: dict, ttl: int = 3600) -> None:
        eid = self._norm(query)
        blob = json.dumps(payload)
        pipe = self.r.pipeline()
        pipe.set(self._key(tenant, f"x:{eid}"), blob, ex=ttl)
        pipe.hset(self._key(tenant, f"e:{eid}"), mapping={"vec": np.asarray(qvec, np.float32).tobytes(), "payload": blob})
        pipe.expire(self._key(tenant, f"e:{eid}"), ttl)
        existing = [i.decode() for i in self.r.lrange(self._key(tenant, "ids"), 0, -1)]
        if eid not in existing:
            pipe.rpush(self._key(tenant, "ids"), eid)
            if len(existing) >= self.MAX_ENTRIES:
                pipe.lpop(self._key(tenant, "ids"))
        pipe.execute()
        self._synced_len = -1

    def clear(self) -> None:
        self.r.flushall(); self._synced_len = -1; self.hits = self.misses = 0

    def stats(self) -> dict:
        tot = self.hits + self.misses
        return {"hits": self.hits, "misses": self.misses, "hit_ratio": round(self.hits / tot, 4) if tot else 0.0,
                "backend": "redis" if settings.redis_url else "fakeredis"}


_cache: SemanticCache | None = None


def get_cache() -> SemanticCache:
    global _cache
    if _cache is None:
        _cache = SemanticCache()
    return _cache
