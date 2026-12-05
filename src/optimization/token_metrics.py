"""Aggregates exact token-reduction percentages across queries (pruning + caching)."""
from __future__ import annotations

import threading


class TokenLedger:
    def __init__(self):
        self._l = threading.Lock()
        self.baseline = 0
        self.optimized = 0
        self.queries = 0
        self.cache_saved = 0

    def record(self, baseline: int, optimized: int, cache_hit: bool = False) -> None:
        with self._l:
            self.queries += 1
            self.baseline += baseline
            if cache_hit:
                self.cache_saved += baseline
            else:
                self.optimized += optimized

    def summary(self) -> dict:
        with self._l:
            red = round(100 * (1 - self.optimized / self.baseline), 2) if self.baseline else 0.0
            return {"queries": self.queries, "baseline_tokens": self.baseline,
                    "optimized_tokens": self.optimized, "tokens_saved_by_cache": self.cache_saved,
                    "reduction_pct": red}


ledger = TokenLedger()
