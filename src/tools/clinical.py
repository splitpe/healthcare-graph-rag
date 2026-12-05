"""Typed LangChain @tool functions bound to the LangGraph reasoning node."""
from __future__ import annotations

import re
from typing import Any

from langchain_core.tools import tool

from . import phi

_CITE = re.compile(r"\[Source:\s*([^|\]]+?)\s*\|\s*([^\]]+?)\s*\]")
_WORD = re.compile(r"[a-z0-9][a-z0-9\-\.]+")
_STOP = {"the", "and", "with", "for", "that", "this", "are", "was", "has", "have", "from", "not", "its", "may", "can", "when"}


@tool
def phi_redaction_scrubber(text: str) -> dict[str, Any]:
    """Redact HIPAA/DISHA PHI identifiers (names, SSN, MRN, phone, email, DOB, addresses, IDs) from text.
    Returns {"redacted": str, "counts": {identifier: n}}."""
    red, counts = phi.redact(text)
    return {"redacted": red, "counts": counts}


def verify_claim(claim: str, subgraph_context: str) -> dict[str, Any]:
    """Core logic (also used directly by the verify node)."""
    cites = _CITE.findall(claim)
    if not cites:
        return {"supported": False, "reason": "no inline citation", "citations": [], "overlap": 0.0}
    ctx_lines = {(d.strip(), e.strip()): line for line in subgraph_context.splitlines()
                 for d, e in _CITE.findall(line)[:1]}
    body = _CITE.sub("", claim).lower()
    toks = {w for w in _WORD.findall(body) if w not in _STOP}
    best, missing = 0.0, []
    for d, e in cites:
        line = ctx_lines.get((d.strip(), e.strip()))
        if line is None:
            missing.append(f"{d}|{e}")
            continue
        ltoks = {w for w in _WORD.findall(_CITE.sub("", line).lower())}
        if toks:
            best = max(best, len(toks & ltoks) / len(toks))
    ok = not missing and best >= 0.6
    return {"supported": ok, "citations": [f"{d}|{e}" for d, e in cites], "missing": missing,
            "overlap": round(best, 3), "reason": "ok" if ok else ("citation not in retrieved context" if missing else "low lexical support")}


@tool
def citation_verifier(claim: str, subgraph_context: str) -> dict[str, Any]:
    """Verify a claim carries inline [Source: Doc_ID | Node/Edge_ID] citations that exist in the retrieved
    subgraph context and that the cited evidence lexically supports the claim."""
    return verify_claim(claim, subgraph_context)
