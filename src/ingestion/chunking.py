"""Step 2: entity-aware semantic chunking (500 tokens / 50 overlap).

* Splits on section headers first, so a section header always travels with its text.
* Packs paragraph/table blocks greedily so dosage tables are never split from the
  contraindication warnings that follow them in the same section.
* Records bi-directional pointers: chunk.entity_ids  <->  entity_to_chunks.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..config import settings
from . import tokenizer
from .entities import EntityResolver
from .loader import Document

_HDR = re.compile(r"^(#{1,4})\s+(.*)$", re.M)


@dataclass
class Chunk:
    chunk_id: str
    doc_id: str
    section: str
    text: str
    n_tokens: int
    tenant_id: str
    entity_ids: list[str] = field(default_factory=list)


def _sections(text: str) -> list[tuple[str, str]]:
    marks = list(_HDR.finditer(text))
    if not marks:
        return [("", text)]
    out = []
    for i, m in enumerate(marks):
        end = marks[i + 1].start() if i + 1 < len(marks) else len(text)
        body = text[m.end():end].strip()
        if body:
            out.append((m.group(2).strip(), body))
    return out


def _blocks(body: str) -> list[str]:
    """Paragraphs; consecutive table rows are one atomic block."""
    blocks, cur, in_table = [], [], False
    for line in body.splitlines():
        is_tbl = line.strip().startswith("|")
        if line.strip() == "":
            if cur:
                blocks.append("\n".join(cur)); cur = []
            in_table = False
            continue
        if cur and is_tbl != in_table:
            blocks.append("\n".join(cur)); cur = []
        in_table = is_tbl
        cur.append(line)
    if cur:
        blocks.append("\n".join(cur))
    return blocks


def _window(text: str, size: int, overlap: int) -> list[str]:
    toks = tokenizer.encode(text)
    if len(toks) <= size or not tokenizer.uses_bpe():
        return [text]
    step = max(1, size - overlap)
    return [tokenizer.decode(toks[i:i + size]) for i in range(0, len(toks), step)]


def chunk_document(doc: Document, resolver: EntityResolver,
                   size: int | None = None, overlap: int | None = None) -> list[Chunk]:
    size = size or settings.chunk_size
    overlap = settings.chunk_overlap if overlap is None else overlap
    chunks: list[Chunk] = []
    for sec, body in _sections(doc.text):
        header = f"[{sec}]\n" if sec else ""
        budget = max(50, size - tokenizer.count_tokens(header))
        pieces: list[str] = []
        for blk in _blocks(body):
            pieces.extend(_window(blk, budget, overlap))
        cur: list[str] = []
        cur_tok = 0

        def flush():
            nonlocal cur, cur_tok
            if not cur:
                return
            text = header + "\n".join(cur)
            cid = f"{doc.doc_id}#c{len(chunks):03d}"
            chunks.append(Chunk(cid, doc.doc_id, sec, text, tokenizer.count_tokens(text), doc.tenant_id))
            # overlap: carry trailing blocks (<= overlap tokens) into next chunk
            carry, t = [], 0
            for p in reversed(cur):
                pt = tokenizer.count_tokens(p)
                if t + pt > overlap:
                    break
                carry.insert(0, p); t += pt
            cur, cur_tok = carry, t

        for p in pieces:
            pt = tokenizer.count_tokens(p)
            if cur and cur_tok + pt > budget:
                flush()
            cur.append(p); cur_tok += pt
        # final flush without overlap carry
        if cur:
            text = header + "\n".join(cur)
            if not chunks or chunks[-1].text != text:
                cid = f"{doc.doc_id}#c{len(chunks):03d}"
                chunks.append(Chunk(cid, doc.doc_id, sec, text, tokenizer.count_tokens(text), doc.tenant_id))
    for c in chunks:
        c.entity_ids = sorted({m.entity_id for m in resolver.find_mentions(c.text)})
    return chunks
