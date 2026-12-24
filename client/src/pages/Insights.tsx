import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Bars, Columns } from '../charts'
import { api } from '../lib/api'
import { money, percent } from '../lib/format'
import type { Metrics } from '../lib/types'
import { Load, PageHead, Tabs } from '../ui'

const Stat = ({ label, value, note }: { label: string; value: string; note?: string }) => <div className="stat"><span>{label}</span><strong>{value}</strong>{note && <small>{note}</small>}</div>
const minutes = (m: number | null) => (m == null ? 'No data' : m < 60 ? `${Math.round(m)} min` : `${(m / 60).toFixed(1)} h`)
const seconds = (ms: number | null) => (ms == null ? 'No data' : `${(ms / 1000).toFixed(1)} s`)

export function Insights() {
  const [days, setDays] = useState('30')
  const q = useQuery({ queryKey: ['metrics', Number(days)], queryFn: () => api.get<Metrics>(`/metrics?days=${days}`) })
  return (
    <>
      <PageHead title="Insights" />
      <Tabs value={days} onChange={setDays} items={[['7', '7 days'], ['30', '30 days'], ['90', '90 days']]} />
      <Load q={q}>{({ business: b, collections, ai }) => (
        <div className="stack">
          <h2>Business</h2>
          <div className="stats" style={{ margin: 0 }}>
            <Stat label="Won" value={money(b.won_value, b.currency, true)} note={b.win_rate == null ? 'No deals closed yet' : `${b.won} deals, win rate ${percent(b.win_rate)}`} />
            <Stat label="New customers" value={String(b.new_contacts)} />
            <Stat label="To collect" value={money(b.outstanding, b.currency, true)} note={`${money(b.overdue_value, b.currency, true)} overdue`} />
            <Stat label="Usual time to first reply" value={minutes(b.first_reply_minutes)} note={b.sla_met == null ? undefined : `${percent(b.sla_met)} replied on time`} />
          </div>
          <section className="card"><h2>Payments received</h2><Columns data={collections} label="Received" /></section>
          <section className="card"><h2>Open pipeline by stage</h2><Bars rows={b.pipeline.map((p) => ({ label: p.stage, value: p.value, note: String(p.count) }))} format={(v) => money(v, b.currency, true)} /></section>
          {ai && <>
            <h2>Assistant and agents</h2>
            <div className="stats" style={{ margin: 0 }}>
              <Stat label="Drafts you approved" value={percent(ai.acceptance_rate)} note={`${ai.approved} approved, ${ai.approved_after_edit} after edits, ${ai.rejected} dismissed`} />
              <Stat label="Answers rated helpful" value={percent(ai.helpful_rate)} note={`${ai.helpful} up, ${ai.not_helpful} down`} />
              <Stat label="Questions your documents cover" value={percent(ai.document_coverage)} />
              <Stat label="Accuracy test" value={ai.last_eval ? percent(ai.last_eval.hit_at_5) : 'Not run'} note={ai.last_eval ? `right source in top five, ${ai.last_eval.cases} questions` : 'Run it from Documents'} />
            </div>
            <section className="card stack"><h2>AI use this month</h2><div className="meter"><i style={{ width: `${Math.min(100, (ai.tokens_this_month / Math.max(1, ai.token_limit)) * 100)}%` }} /></div><small>{ai.tokens_this_month.toLocaleString('en-IN')} of {ai.token_limit.toLocaleString('en-IN')} tokens. Agents stop at the limit, so the bill cannot run away.</small></section>
            {ai.agents.length > 0 && <section className="card"><h2>Each agent</h2><div className="table-wrap"><table><thead><tr><th>Agent</th><th className="num">Runs</th><th className="num">Finished</th><th className="num">First words</th><th className="num">Typical time</th><th className="num">Slowest 5%</th><th className="num">Tokens</th><th className="num">Cost</th></tr></thead><tbody>{ai.agents.map((a) => <tr key={a.agent}><td>{a.agent.replace(/_/g, ' ')}</td><td className="num">{a.runs}</td><td className="num">{percent(a.success_rate)}</td><td className="num">{seconds(a.first_token_ms)}</td><td className="num">{seconds(a.p50_ms)}</td><td className="num">{seconds(a.p95_ms)}</td><td className="num">{a.tokens.toLocaleString('en-IN')}</td><td className="num">${a.cost_usd.toFixed(4)}</td></tr>)}</tbody></table></div></section>}
          </>}
        </div>
      )}</Load>
    </>
  )
}
