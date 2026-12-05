"""Step 3 (part 1): sub-word tokenization for strict context budgeting (tiktoken)."""
from __future__ import annotations

from functools import lru_cache


@lru_cache(maxsize=1)
def _enc():
    try:
        import tiktoken
        return tiktoken.get_encoding("cl100k_base")
    except Exception:  # offline / no cached BPE file
        return None


def encode(text: str) -> list[int]:
    e = _enc()
    if e is None:
        return [hash(w) & 0xFFFF for w in text.split()]
    return e.encode(text)


def decode(tokens: list[int], text_fallback: str | None = None) -> str:
    e = _enc()
    return e.decode(tokens) if e else (text_fallback or "")


def count_tokens(text: str) -> int:
    return len(encode(text))


def uses_bpe() -> bool:
    return _enc() is not None
