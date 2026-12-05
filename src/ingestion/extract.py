"""Step 1 (b): entity-relation triple extraction.

Primary: lexicon-driven, relation-cue extractor (deterministic, offline).
Optional: LLM extractor (temperature 0.1) merged in when an API key is configured.
Triple: {"head", "relation", "tail", "provenance": chunk_id}
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, asdict

from ..config import settings
from .chunking import Chunk
from .entities import EntityResolver

# (regex on text *between* two consecutive mentions, relation, base weight)
CUES: list[tuple[re.Pattern, str, float]] = [(re.compile(p, re.I), r, w) for p, r, w in [
    (r"requires dose adjustment in", "REQUIRES_DOSE_ADJUSTMENT_IN", 0.9),
    (r"requires prior authorization under", "REQUIRES_PRIOR_AUTH", 1.0),
    (r"is contraindicated with|contraindicated with", "CONTRAINDICATED_WITH", 1.0),
    (r"increases the risk of", "INCREASES_RISK_OF", 0.95),
    (r"when co-prescribed with", "INTERACTS_WITH", 0.9),
    (r"is metabolized by", "METABOLIZED_BY", 0.8),
    (r"inhibits", "INHIBITS", 0.85),
    (r"is a preferred alternative to", "ALTERNATIVE_TO", 0.6),
    (r"is indicated for", "INDICATED_FOR", 0.7),
    (r"is monitored with", "MONITORED_BY", 0.6),
    (r"is governed by(?: renal dosing)?(?: policy)?|are governed by", "GOVERNED_BY", 0.8),
    (r"does not require prior authorization for", "EXEMPT_FROM_PRIOR_AUTH", 0.7),
    (r"requires(?: documented| minimum necessary| explicit)?", "REQUIRES", 0.6),
    (r"maps to", "CODED_AS", 0.5),
]]
_IN = re.compile(r"^\s*(?:in|with)\s*$", re.I)
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z\[])|\n")


@dataclass
class Triple:
    head: str
    relation: str
    tail: str
    provenance: str          # chunk id
    doc_id: str = ""
    weight: float = 0.5
    text: str = ""           # supporting sentence

    @property
    def edge_id(self) -> str:
        return f"E:{self.head.split(':',1)[-1]}-{self.relation}-{self.tail.split(':',1)[-1]}"

    def to_json(self) -> dict:
        d = asdict(self); d["edge_id"] = self.edge_id
        return d


def rule_extract(chunk: Chunk, resolver: EntityResolver) -> list[Triple]:
    out: list[Triple] = []
    for sent in _SENT.split(chunk.text):
        sent = sent.strip()
        if len(sent) < 8 or sent.startswith("|"):
            continue
        ms = resolver.find_mentions(sent)
        if len(ms) < 2:
            continue
        subject = ms[0]
        for prev, cur in zip(ms, ms[1:]):
            if prev.entity_id == cur.entity_id:
                continue
            between = sent[prev.end:cur.start].strip(" ,;()")
            if _IN.match(between):
                out.append(Triple(prev.entity_id, "OCCURS_IN", cur.entity_id, chunk.chunk_id, chunk.doc_id, 0.5, sent))
                continue
            for pat, rel, w in CUES:
                if pat.search(between):
                    head = subject if rel not in ("OCCURS_IN",) else prev
                    if head.entity_id != cur.entity_id:
                        out.append(Triple(head.entity_id, rel, cur.entity_id, chunk.chunk_id, chunk.doc_id, w, sent))
                    break
    return out


_LLM_PROMPT = """Extract clinical knowledge-graph triples from the text. Return ONLY a JSON list of
{{"head": <name>, "relation": <UPPER_SNAKE edge type>, "tail": <name>}}. Use only facts stated in the text.

TEXT:
{text}"""


def llm_extract(chunk: Chunk, resolver: EntityResolver) -> list[Triple]:
    from langchain_anthropic import ChatAnthropic
    llm = ChatAnthropic(model=settings.llm_model, temperature=settings.extraction_temperature,
                        api_key=settings.anthropic_api_key, max_tokens=800)
    raw = llm.invoke(_LLM_PROMPT.format(text=chunk.text)).content
    raw = raw if isinstance(raw, str) else "".join(b.get("text", "") for b in raw)
    m = re.search(r"\[.*\]", raw, re.S)
    out = []
    for t in json.loads(m.group(0)) if m else []:
        h, ta = resolver.resolve(t.get("head", "")), resolver.resolve(t.get("tail", ""))
        if h and ta and h != ta:
            out.append(Triple(h, str(t["relation"]).upper(), ta, chunk.chunk_id, chunk.doc_id, 0.6, ""))
    return out


def extract_triples(chunks: list[Chunk], resolver: EntityResolver, use_llm: bool = False) -> list[Triple]:
    seen: dict[tuple, Triple] = {}
    for c in chunks:
        ts = rule_extract(c, resolver)
        if use_llm and settings.llm_enabled:
            try:
                ts += llm_extract(c, resolver)
            except Exception:  # noqa: BLE001
                pass
        for t in ts:
            k = (t.head, t.relation, t.tail)
            if k in seen:
                seen[k].weight = min(1.0, seen[k].weight + 0.05)   # corroboration boosts weight
            else:
                seen[k] = t
    return list(seen.values())
