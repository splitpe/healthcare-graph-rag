// Grafana k6: staged ramp 50 -> 500 -> 1000 VUs against concurrent multi-hop Graph RAG queries.
// Run: k6 run -e BASE_URL=https://<app>.azurecontainerapps.io --summary-export=reports/k6_summary.json tests/load/k6_stress_test.js
import http from 'k6/http';
import { check, sleep } from 'k6';
import { Rate, Counter } from 'k6/metrics';

const BASE = __ENV.BASE_URL || 'http://localhost:8000';
const drugs = ['apixaban', 'rivaroxaban', 'metformin', 'spironolactone', 'digoxin', 'warfarin', 'simvastatin', 'clarithromycin', 'fluconazole', 'amiodarone', 'lisinopril', 'ketoconazole'];
const asks = [
  'For a CKD stage 4 patient on {d}, what dose rule and prior authorization policy apply?',
  'Which drugs are contraindicated with {d} and what outcome risk follows?',
  'What enzyme does {d} depend on and what monitoring is required?',
  'Which policy governs {d} and what does it require?',
];
const circuitOpen = new Rate('circuit_breaker_responses');
const degraded = new Counter('degraded_responses');

export const options = {
  stages: [
    { duration: '1m', target: 50 }, { duration: '2m', target: 500 }, { duration: '1m', target: 1000 },
    { duration: '2m', target: 1000 }, { duration: '1m', target: 0 },
  ],
  thresholds: {
    http_req_duration: ['p(95)<2500'],
    http_req_failed: ['rate<0.01'],
    circuit_breaker_responses: ['rate>=0'],
  },
};

export default function () {
  const d = drugs[Math.floor(Math.random() * drugs.length)];
  const q = asks[Math.floor(Math.random() * asks.length)].replace('{d}', d) + (Math.random() < 0.5 ? '' : ' ' + Math.floor(Math.random() * 1e4));
  const r = http.post(`${BASE}/api/query`, JSON.stringify({ query: q, max_hops: 3 }), { headers: { 'Content-Type': 'application/json' } });
  check(r, { 'status 200': (x) => x.status === 200, 'has answer': (x) => x.status === 200 && x.json('answer') !== '' });
  if (r.status === 200) {
    const st = r.json('status'); circuitOpen.add(r.json('sre_state') === 'OPEN');
    if (st === 'degraded') degraded.add(1);
  }
  sleep(Math.random());
}

export function handleSummary(data) {
  return { 'tests/load/reports/k6_summary.json': JSON.stringify(data, null, 2) };
}
