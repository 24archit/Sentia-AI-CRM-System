import { useState } from 'react'
import { day, money } from './lib/format'

export function Bars({ rows, format }: { rows: { label: string; value: number; note?: string }[]; format: (v: number) => string }) {
  const max = Math.max(...rows.map((r) => r.value), 1)
  return (
    <div className="bars" role="table">
      {rows.map((r) => (
        <div key={r.label} role="row" style={{ display: 'contents' }}>
          <span role="rowheader">{r.label}</span>
          <span role="presentation" title={`${r.label}: ${format(r.value)}`}><i style={{ width: `${(r.value / max) * 100}%` }} /></span>
          <span role="cell" className="num">{format(r.value)}{r.note && <small> · {r.note}</small>}</span>
        </div>
      ))}
    </div>
  )
}

export function Columns({ data, label }: { data: { day: string; value: number }[]; label: string }) {
  const [at, setAt] = useState<number | null>(null)
  const [table, setTable] = useState(false)
  const max = Math.max(...data.map((d) => d.value), 1)
  const W = 600, H = 150, step = W / data.length, bar = Math.min(24, step - 2)
  const total = data.reduce((s, d) => s + d.value, 0)
  if (!total) return <p className="muted">No payments recorded in this period.</p>
  return (
    <div className="stack">
      {table ? (
        <div className="table-wrap"><table><thead><tr><th>Day</th><th className="num">{label}</th></tr></thead><tbody>{data.filter((d) => d.value).map((d) => <tr key={d.day}><td>{day(d.day)}</td><td className="num">{money(d.value)}</td></tr>)}</tbody></table></div>
      ) : (
        <div className="columns" onPointerLeave={() => setAt(null)}>
          <svg viewBox={`0 0 ${W} ${H + 20}`} preserveAspectRatio="none" role="img" aria-label={`${label}, ${money(total)} in total`}
            onPointerMove={(e) => { const r = e.currentTarget.getBoundingClientRect(); setAt(Math.max(0, Math.min(data.length - 1, Math.floor(((e.clientX - r.left) / r.width) * data.length)))) }}>
            <line x1="0" x2={W} y1={H} y2={H} stroke="var(--line)" vectorEffect="non-scaling-stroke" />
            {data.map((d, i) => { const h = (d.value / max) * (H - 24); return h > 0 && <rect key={d.day} x={i * step + (step - bar) / 2} y={H - h} width={bar} height={h} rx="3" fill="var(--chart)" opacity={at === null || at === i ? 1 : 0.45} /> })}
          </svg>
          {at !== null && <div className="tip" style={{ left: `${Math.min(88, Math.max(12, ((at + 0.5) / data.length) * 100))}%` }}>{day(data[at].day)}: {money(data[at].value)}</div>}
          <div className="row spread"><small>{day(data[0].day)}</small><small>{day(data.at(-1)!.day)}</small></div>
        </div>
      )}
      <button type="button" className="btn ghost" style={{ justifySelf: 'start' }} onClick={() => setTable(!table)}>{table ? 'Show chart' : 'Show as table'}</button>
    </div>
  )
}
