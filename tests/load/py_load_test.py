"""Local load driver (used because k6/JMeter are not installed in this sandbox).
Mirrors the k6 stages at reduced scale, optionally with fault injection to exercise SRE -> RCA.
usage: python -m tests.load.py_load_test [--url URL] [--peak 200] [--chaos]"""
import argparse, asyncio, json, random, statistics, time
import httpx

DRUGS = ["apixaban", "rivaroxaban", "metformin", "spironolactone", "digoxin", "warfarin", "simvastatin", "clarithromycin", "fluconazole", "amiodarone"]
ASKS = ["For a CKD stage 4 patient on {d}, what dose rule and prior authorization policy apply?",
        "Which drugs are contraindicated with {d} and what outcome risk follows?",
        "What enzyme does {d} depend on and what monitoring is required?"]

async def main(url, peak, chaos, stage_s):
    lat, codes, states = [], {}, {}
    stop = False
    async with httpx.AsyncClient(base_url=url, timeout=30, limits=httpx.Limits(max_connections=peak + 10)) as c:
        await c.post("/api/admin/reset")
        async def vu(target_at):
            while not stop:
                if vu.active < target_at():
                    pass
                q = random.choice(ASKS).format(d=random.choice(DRUGS)) + (f" {random.randint(0, 9999)}" if random.random() < .5 else "")
                t = time.perf_counter()
                try:
                    r = await c.post("/api/query", json={"query": q, "max_hops": 3})
                    codes[r.status_code] = codes.get(r.status_code, 0) + 1
                    if r.status_code == 200:
                        j = r.json(); states[j["sre_state"]] = states.get(j["sre_state"], 0) + 1
                        lat.append((time.perf_counter() - t) * 1000)
                except Exception:
                    codes["err"] = codes.get("err", 0) + 1
                await asyncio.sleep(random.random() * 0.2)
        vu.active = 0
        stages = [(peak // 20 or 5, stage_s), (peak // 2, stage_s), (peak, stage_s * 2)]
        tasks = []
        for i, (n, dur) in enumerate(stages):
            if chaos and i == 2:
                await c.post("/api/admin/chaos", json={"latency_ms": 400})
            while len(tasks) < n:
                tasks.append(asyncio.create_task(vu(lambda: n)))
            await asyncio.sleep(dur)
        stop = True
        await asyncio.gather(*tasks, return_exceptions=True)
        if chaos:
            await c.post("/api/admin/chaos", json={"latency_ms": 0})
        m = (await c.get("/api/metrics")).json(); sre = (await c.get("/api/sre")).json()
    lat.sort(); p = lambda q: round(lat[min(len(lat) - 1, int(q * len(lat)))], 1) if lat else None
    tot = sum(codes.values()); err = 1 - codes.get(200, 0) / tot if tot else 1
    rep = {"tool": "py_load_test (k6-equivalent stages, local)", "peak_vus": peak, "chaos": chaos, "requests": tot, "status_codes": codes,
           "error_rate_pct": round(err * 100, 3), "p50_ms": p(.5), "p95_ms": p(.95), "p99_ms": p(.99),
           "sre_states_seen_in_responses": states, "sre_transitions": sre["transitions"],
           "cache": m["cache"], "tokens": m["tokens"], "p95_target_met": bool(lat) and p(.95) < 2500, "error_target_met": err < .01}
    print(json.dumps({k: v for k, v in rep.items() if k != "sre_transitions"}, indent=1))
    name = "local_load_chaos.json" if chaos else "local_load.json"
    json.dump(rep, open(f"tests/load/reports/{name}", "w"), indent=2)

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--peak", type=int, default=200); ap.add_argument("--chaos", action="store_true"); ap.add_argument("--stage", type=int, default=15)
    a = ap.parse_args(); asyncio.run(main(a.url, a.peak, a.chaos, a.stage))
