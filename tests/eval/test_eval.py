import asyncio, pytest
from src.graph.workflow import run_query
from src.ingestion.pipeline import get_kb
from src.optimization.cache import get_cache
from .golden import GOLDEN

def test_kpis():
    kb = get_kb(); get_cache().clear()
    rec = hit = 0; mh_ok = mh_n = 0
    for q, hops, exp in GOLDEN:
        r = kb.retrieve(q)
        ids = {e.triple.edge_id for e in r.edges}
        found = sum(x in ids for x in exp); rec += found; hit += len(exp)
        if hops >= 2:
            mh_n += 1; mh_ok += found == len(exp)
        if found < len(exp): print("MISS", q, [x for x in exp if x not in ids])
    recall = rec / hit; acc = mh_ok / mh_n
    print(f"recall@K={recall:.3f} multihop_acc={acc:.3f}")
    assert recall >= 0.90 and acc >= 0.88

def test_faithfulness_and_token_reduction():
    async def go():
        out = []
        for q, *_ in GOLDEN:
            out.append(await run_query(q))
        return out
    rs = asyncio.run(go())
    assert all(r["faithfulness"] >= 0.95 for r in rs)
    assert sum(r["tokens"]["reduction_pct"] for r in rs) / len(rs) >= 40
