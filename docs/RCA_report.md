# Root Cause Analysis - INC-20261205-111348-2533

- **Generated:** 2026-12-05 11:13:48 UTC by the RCA Agent (LangGraph diagnostic subgraph)
- **Trigger:** SRE state transition `HALF_OPEN -> DEGRADED`
- **SRE metrics at trigger:** `{'p95_ms': 3142.7, 'error_rate': 0.0, 'inflight': 0, 'n429': 0, 'ru_throttles': 0, 'mcp_timeouts': 0}`
- **Automatic actions taken:** throttle max_hops to 1; route synthesis to fallback model

## 1. Impact
- Traces correlated: 346 (window) vs 200 (baseline)
- Mean end-to-end latency: **1349.5 ms** (baseline 4005.0 ms)
- Failed requests: 0; cache hit ratio in window: 0.494
- Mean faithfulness: 1.0; mean recall proxy: 1.0
- Peak in-flight requests: 155; requests served by fallback model: 175

## 2. Stage-level latency correlation (mean ms)
| Stage | Baseline | Incident window | Delta |
|---|---|---|---|
| cache_lookup | 10.4 | 4.7 | -5.7 |
| graph_traversal | 519.9 | 431.0 | -88.9 |
| guard | 0.6 | 0.6 | 0.0 |
| llm_synthesis | 0.1 | 0.1 | 0.0 |
| verify | 0.5 | 0.6 | 0.1 |

## 3. Ranked root-cause hypotheses
### 1. Capacity saturation / concurrency spike  (confidence 0.88)
**Evidence:** peak in-flight requests 155; P95 3142.7 ms vs mean baseline 4005.0 ms.

**Remediation:**
- Scale out Azure Container Apps (HTTP-concurrency scale rule, min replicas >= 2)
- Increase CPU/memory per replica
- Put a request queue / rate limit at the ingress

## 4. Follow-ups
- Re-run `tests/load/k6_stress_test.js` after remediation and confirm P95 < 2,500 ms with error rate < 1%.
- Confirm the SRE agent returns to `NORMAL` (see `/api/sre`).
