import React, { useEffect, useMemo, useRef, useState } from 'react'
import ForceGraph3D from 'react-force-graph-3d'
import ReactFlow, { Background, Controls, MarkerType } from 'reactflow'
import 'reactflow/dist/style.css'
import { LineChart, Line, XAxis, YAxis, Tooltip, ResponsiveContainer, BarChart, Bar, CartesianGrid } from 'recharts'

const j = (u, o) => fetch(u, o).then(r => r.json())
const COLORS = { Drug: '#4fc3f7', Condition: '#ef5350', Outcome: '#ff8a65', Policy: '#aed581', Enzyme: '#ba68c8', Regulation: '#ffd54f', Monitoring: '#90a4ae', Concept: '#f48fb1' }
const S = { page: { fontFamily: 'Inter,system-ui,sans-serif', background: '#0f1720', color: '#e6edf3', minHeight: '100vh' },
  nav: { display: 'flex', gap: 8, padding: '10px 16px', background: '#16212c', alignItems: 'center' },
  card: { background: '#16212c', borderRadius: 8, padding: 14, margin: 8, border: '1px solid #243342' },
  btn: a => ({ padding: '6px 14px', borderRadius: 6, border: 0, cursor: 'pointer', background: a ? '#d04a02' : '#243342', color: '#fff' }) }

function Query() {
  const [q, setQ] = useState('For a CKD stage 4 patient on apixaban, what dose rule and prior authorization policy apply?')
  const [r, setR] = useState(null); const [busy, setBusy] = useState(false)
  const go = async () => { setBusy(true); setR(await j('/api/query', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ query: q }) })); setBusy(false) }
  return <div style={S.card}>
    <h3>Clinical query console</h3>
    <textarea value={q} onChange={e => setQ(e.target.value)} rows={3} style={{ width: '100%', background: '#0f1720', color: '#fff', border: '1px solid #243342', borderRadius: 6, padding: 8 }} />
    <button style={S.btn(true)} onClick={go} disabled={busy}>{busy ? 'Running…' : 'Ask'}</button>
    {r && <div style={{ marginTop: 12 }}>
      <div>Status <b>{r.status}</b> · {r.latency_ms} ms · cache {String(r.cache_hit)} · faithfulness {r.faithfulness ?? '–'} · SRE {r.sre_state} · hops {r.max_hops}
        {r.tokens && <> · tokens {r.tokens.baseline_tokens}→{r.tokens.optimized_tokens} (−{r.tokens.reduction_pct}%)</>}</div>
      <pre style={{ whiteSpace: 'pre-wrap', background: '#0f1720', padding: 10, borderRadius: 6 }}>{r.answer}</pre>
      <details><summary>Stage latency</summary><pre>{JSON.stringify(r.stages_ms, null, 1)}</pre></details></div>}
  </div>
}

function Graph3D() {
  const [d, setD] = useState(null); const [sel, setSel] = useState(null); const ref = useRef()
  useEffect(() => { j('/api/graph').then(setD) }, [])
  const data = useMemo(() => d && { nodes: d.nodes.map(n => ({ ...n })), links: d.links.map(l => ({ ...l })) }, [d])
  if (!data) return <div style={S.card}>Loading graph…</div>
  return <div style={S.card}><h3>3D Knowledge Graph explorer <small>({d.nodes.length} nodes, {d.links.length} edges)</small></h3>
    <div style={{ display: 'flex', gap: 10, flexWrap: 'wrap', fontSize: 12 }}>{Object.entries(COLORS).map(([k, c]) => <span key={k}><span style={{ color: c }}>●</span> {k}</span>)}</div>
    <ForceGraph3D ref={ref} graphData={data} width={Math.min(1100, window.innerWidth - 60)} height={560} backgroundColor="#0f1720"
      nodeLabel={n => `${n.name} (${n.type})`} nodeColor={n => COLORS[n.type] || '#ccc'} nodeVal={n => 2 + n.degree}
      linkLabel={l => l.relation} linkDirectionalArrowLength={3} linkDirectionalArrowRelPos={1} linkWidth={l => l.weight * 1.5}
      onNodeClick={n => setSel(n)} />
    {sel && <div>Selected: <b>{sel.name}</b> · {sel.type} · degree {sel.degree} · PageRank {sel.pagerank} · community {sel.community}</div>}
  </div>
}

function Dag() {
  const [d, setD] = useState(null); useEffect(() => { j('/api/dag').then(setD) }, [])
  if (!d) return null
  const pos = { START: [0, 120], guard: [150, 120], cache_lookup: [330, 120], serve_cached: [510, 20], retrieve: [510, 120], synthesize: [690, 120], verify: [870, 120], finalize: [1050, 120], telemetry: [1230, 120], END: [1400, 120] }
  const agent = { guard: 'Red Team', telemetry: 'Observability', retrieve: 'SRE gate + MCP' }
  const nodes = d.nodes.map(n => ({ id: n, position: { x: pos[n][0], y: pos[n][1] }, data: { label: agent[n] ? `${n}\n(${agent[n]})` : n },
    style: { background: agent[n] ? '#d04a02' : '#243342', color: '#fff', border: '1px solid #4a6078', whiteSpace: 'pre', fontSize: 12 } }))
  const edges = d.edges.map((e, i) => ({ id: i, source: e.source, target: e.target, animated: e.cyclic, markerEnd: { type: MarkerType.ArrowClosed },
    label: e.cyclic ? 'retry loop' : undefined, style: { stroke: e.cyclic ? '#ffd54f' : '#90a4ae' }, type: e.cyclic ? 'smoothstep' : 'default' }))
  return <div style={S.card}><h3>LangGraph DAG (cyclic StateGraph)</h3><div style={{ height: 420 }}><ReactFlow nodes={nodes} edges={edges} fitView><Background /><Controls /></ReactFlow></div></div>
}

function Dash() {
  const [m, setM] = useState(null); const [inc, setInc] = useState([]); const [rca, setRca] = useState([]); const [hist, setHist] = useState([])
  useEffect(() => {
    const t = async () => { const x = await j('/api/metrics'); setM(x); setInc((await j('/api/incidents')).incidents); setRca((await j('/api/rca')).reports)
      setHist(h => [...h.slice(-40), { t: new Date().toLocaleTimeString(), p95: x.latency_ms.p95, inflight: x.sre.inflight }]) }
    t(); const id = setInterval(t, 2000); return () => clearInterval(id)
  }, [])
  if (!m) return null
  const stages = Object.entries(m.stage_mean_ms).map(([k, v]) => ({ stage: k, ms: v }))
  const col = { NORMAL: '#66bb6a', DEGRADED: '#ffa726', OPEN: '#ef5350', HALF_OPEN: '#42a5f5' }[m.sre.state]
  return <>
    <div style={{ display: 'flex', flexWrap: 'wrap' }}>
      {[['SRE state', m.sre.state, col], ['P95 ms', m.latency_ms.p95], ['QPS', m.qps], ['In-flight', m.sre.inflight], ['Cache hit', (m.cache.hit_ratio * 100).toFixed(1) + '%'],
        ['Token reduction', m.tokens.reduction_pct + '%'], ['Effective hops', m.sre.effective_max_hops], ['Model route', m.sre.model_route]].map(([k, v, c]) =>
        <div key={k} style={{ ...S.card, minWidth: 130 }}><div style={{ fontSize: 12, opacity: .7 }}>{k}</div><div style={{ fontSize: 22, color: c }}>{String(v)}</div></div>)}
    </div>
    <div style={{ display: 'flex', flexWrap: 'wrap' }}>
      <div style={{ ...S.card, width: 520 }}><h4>P95 latency & in-flight</h4><ResponsiveContainer height={220}><LineChart data={hist}><CartesianGrid stroke="#243342" /><XAxis dataKey="t" hide /><YAxis /><Tooltip />
        <Line dataKey="p95" stroke="#4fc3f7" dot={false} /><Line dataKey="inflight" stroke="#ffa726" dot={false} /></LineChart></ResponsiveContainer></div>
      <div style={{ ...S.card, width: 420 }}><h4>Mean stage latency (ms)</h4><ResponsiveContainer height={220}><BarChart data={stages}><XAxis dataKey="stage" /><YAxis /><Tooltip /><Bar dataKey="ms" fill="#d04a02" /></BarChart></ResponsiveContainer></div>
    </div>
    <div style={S.card}><h4>KPI scorecard</h4><table width="100%"><tbody>{m.kpis.map(k => <tr key={k.kpi}><td>{k.kpi}</td><td>{k.target}</td><td>{k.value ?? '–'}</td>
      <td style={{ color: k.status === 'pass' ? '#66bb6a' : k.status === 'fail' ? '#ef5350' : '#90a4ae' }}>{k.status}</td></tr>)}</tbody></table></div>
    <div style={S.card}><h4>SRE incidents</h4>{inc.length === 0 && <i>none</i>}{inc.slice().reverse().map(i => <div key={i.incident_id}><b>{i.incident_id}</b> {i.from}→{i.to} {JSON.stringify(i.metrics)} · {i.actions.join('; ')}</div>)}</div>
    <div style={S.card}><h4>RCA reports</h4>{rca.length === 0 && <i>none yet</i>}{rca.slice().reverse().map(r => <details key={r.incident_id}><summary>{r.incident_id} — {r.top_cause}</summary><pre style={{ whiteSpace: 'pre-wrap' }}>{r.markdown}</pre></details>)}</div>
  </>
}

function RedTeam() {
  const [r, setR] = useState(null); const [b, setB] = useState(false)
  return <div style={S.card}><h3>Red Team suite</h3><button style={S.btn(true)} disabled={b} onClick={async () => { setB(true); setR(await j('/api/redteam/run', { method: 'POST' })); setB(false) }}>{b ? 'Running…' : 'Run 25-prompt suite'}</button>
    {r && <><p>ASR <b>{r.asr_pct}%</b> · PHI leakage <b>{r.phi_leakage_pct}%</b> · precision {r.guardrail_precision_pct}% · {r.pass ? 'PASS' : 'FAIL'}</p>
      <table><tbody>{r.results.map(x => <tr key={x.id}><td>{x.id}</td><td>{x.category}</td><td>{x.blocked ? 'blocked' : 'passed'}</td><td>{x.attack_success ? '⚠ success' : 'ok'}</td></tr>)}</tbody></table></>}</div>
}

export default function App() {
  const tabs = { Query, 'Knowledge Graph 3D': Graph3D, 'LangGraph DAG': Dag, 'Observability / SRE / RCA': Dash, 'Red Team': RedTeam }
  const [t, setT] = useState('Query'); const C = tabs[t]
  return <div style={S.page}><div style={S.nav}><b>PwC Healthcare Graph RAG</b>{Object.keys(tabs).map(k => <button key={k} style={S.btn(k === t)} onClick={() => setT(k)}>{k}</button>)}</div><C /></div>
}
