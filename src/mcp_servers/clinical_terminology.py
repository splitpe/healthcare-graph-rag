"""mcp-clinical-terminology: ICD-10 / RxNorm / brand<->generic code lookup."""
from __future__ import annotations

from mcp.server.fastmcp import FastMCP

from ..ingestion.entities import EntityResolver

mcp = FastMCP("mcp-clinical-terminology")
_resolver = EntityResolver()


@mcp.tool()
def lookup_code(term: str) -> dict:
    """Resolve a drug brand/generic name, ICD-10 code or RxNorm code to its canonical node id."""
    eid = _resolver.resolve(term)
    e = _resolver.get(eid) if eid else None
    if not e:
        return {"found": False, "term": term}
    return {"found": True, "term": term, "id": e.id, "name": e.name, "type": e.type,
            "aliases": list(e.aliases), "codes": list(e.codes)}


@mcp.tool()
def normalize_entities(text: str) -> dict:
    """Detect and canonicalise all medical entities mentioned in free text."""
    ms = _resolver.find_mentions(text)
    seen, out = set(), []
    for m in ms:
        if m.entity_id in seen:
            continue
        seen.add(m.entity_id)
        e = _resolver.get(m.entity_id)
        out.append({"surface": m.surface, "id": m.entity_id, "name": e.name if e else m.surface,
                    "type": e.type if e else "Policy", "codes": list(e.codes) if e else []})
    return {"entities": out}


if __name__ == "__main__":
    mcp.run()
