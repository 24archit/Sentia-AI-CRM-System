import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ChevronLeft, Handshake, Pencil, Plus } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api } from '../lib/api'
import { day, money, toMinor } from '../lib/format'
import { useSession } from '../lib/session'
import type { Activity, Deal, Page } from '../lib/types'
import { Badge, Button, Empty, Form, Input, Load, Modal, PageHead, Select, Tabs, useAction, useConfirm } from '../ui'
import { ContactPicker, LogForm, Timeline } from './Customers'
import { NewTask } from './Home'

export function DealForm({ deal, contactId, onClose }: { deal?: Deal; contactId?: string; onClose: () => void }) {
  const { org } = useSession()
  const [contact, setContact] = useState(contactId)
  const navigate = useNavigate()
  const save = useAction((v: Record<string, string>) => {
    const custom = Object.fromEntries(org.settings.deal_fields.map((f) => [f.key, f.type === 'number' ? (v[`c_${f.key}`] ? Number(v[`c_${f.key}`]) : null) : v[`c_${f.key}`] || null]))
    const body = { title: v.title, value_minor: toMinor(v.value), expected_close: v.close || null, custom: { ...deal?.custom, ...custom } }
    return deal ? api.patch<Deal>(`/deals/${deal.id}`, body) : api.post<Deal>('/deals', { ...body, stage: v.stage, contact_id: contact })
  }, { done: 'Deal saved', then: (d) => { onClose(); if (!deal) navigate(`/deals/${d.id}`) } })
  return (
    <Modal title={deal ? 'Edit deal' : 'New deal'} onClose={onClose}>
      {!deal && !contactId && <ContactPicker onPick={(c) => setContact(c.id)} />}
      <Form onSubmit={(v) => save.mutate(v)}>
        <Input label="What do they want?" name="title" required defaultValue={deal?.title} placeholder="20 office chairs" />
        <div className="two">
          <Input label={`Value (${org.currency})`} name="value" inputMode="decimal" pattern="[0-9,]*\.?[0-9]{0,2}" defaultValue={deal ? deal.value_minor / 100 : ''} />
          <Input label="Expected close" name="close" type="date" defaultValue={deal?.expected_close ?? ''} />
          {!deal && <Select label="Stage" name="stage">{org.settings.stages.map((s) => <option key={s}>{s}</option>)}</Select>}
          {org.settings.deal_fields.map((f) => f.type === 'select'
            ? <Select key={f.key} label={f.label} name={`c_${f.key}`} defaultValue={String(deal?.custom[f.key] ?? '')}><option value="">Not set</option>{f.options?.map((o) => <option key={o}>{o}</option>)}</Select>
            : <Input key={f.key} label={f.label} name={`c_${f.key}`} type={f.type} step="any" defaultValue={String(deal?.custom[f.key] ?? '')} />)}
        </div>
        <footer><Button onClick={onClose}>Cancel</Button><Button kind="primary" type="submit" busy={save.isPending} disabled={!deal && !contact}>Save</Button></footer>
      </Form>
    </Modal>
  )
}

const Score = ({ d }: { d: Deal }) => <div className="row"><div className="meter grow"><i style={{ width: `${d.score}%` }} /></div><small>Score {d.score}</small></div>

export function Deals() {
  const { org } = useSession()
  const client = useQueryClient()
  const [status, setStatus] = useState<Deal['status']>('open')
  const [adding, setAdding] = useState(false)
  const [over, setOver] = useState('')
  const key = ['deals', status]
  const q = useQuery({ queryKey: key, queryFn: () => api.get<Page<Deal>>(`/deals?status=${status}`) })
  const move = useAction(({ id, stage }: { id: string; stage: string }) => api.patch(`/deals/${id}`, { stage }))
  function drop(id: string, stage: string) {
    setOver('')
    client.setQueryData<Page<Deal>>(key, (old) => old && { ...old, items: old.items.map((d) => (d.id === id ? { ...d, stage } : d)) })
    move.mutate({ id, stage }, { onError: () => client.invalidateQueries({ queryKey: key }) })
  }
  return (
    <>
      <PageHead title="Deals"><Button kind="primary" icon={<Plus size={18} />} onClick={() => setAdding(true)}>New deal</Button></PageHead>
      <Tabs value={status} onChange={setStatus} items={[['open', 'Open'], ['won', 'Won'], ['lost', 'Lost']]} />
      <Load q={q}>{({ items, next }) => {
        if (!items.length) return <Empty icon={<Handshake size={28} />} title={status === 'open' ? 'No open deals' : `No ${status} deals`}>{status === 'open' && <p>Every enquiry becomes a deal you can move from first contact to payment.</p>}</Empty>
        if (status !== 'open') return <ul className="list">{items.map((d) => <li key={d.id}><Link className="item" to={`/deals/${d.id}`}><span className="grow"><strong>{d.title}</strong><span>{[d.contact_name, d.lost_reason].filter(Boolean).join(' · ')}</span></span><span className="num">{money(d.value_minor)}</span></Link></li>)}</ul>
        const stages = [...org.settings.stages, ...new Set(items.map((d) => d.stage).filter((s) => !org.settings.stages.includes(s)))]
        return <>{next && <p className="note">Showing the latest {items.length} deals.</p>}<div className="board">{stages.map((stage) => { const lane = items.filter((d) => d.stage === stage); return (
          <section key={stage} className={`lane ${over === stage ? 'over' : ''}`} aria-label={stage} onDragOver={(e) => { e.preventDefault(); setOver(stage) }} onDragLeave={() => setOver('')} onDrop={(e) => { e.preventDefault(); drop(e.dataTransfer.getData('text'), stage) }}>
            <header><h3>{stage} <span className="muted">{lane.length}</span></h3><small>{money(lane.reduce((s, d) => s + d.value_minor, 0), org.currency, true)}</small></header>
            {lane.map((d) => <Link key={d.id} className="deal" to={`/deals/${d.id}`} draggable onDragStart={(e) => e.dataTransfer.setData('text', d.id)}><strong>{d.title}</strong><span className="row spread"><small>{d.contact_name}</small><span className="num">{money(d.value_minor, org.currency, true)}</span></span><Score d={d} /></Link>)}
          </section>) })}</div></>
      }}</Load>
      {adding && <DealForm onClose={() => setAdding(false)} />}
    </>
  )
}

export function DealPage() {
  const { id } = useParams()
  const { org, can } = useSession()
  const navigate = useNavigate()
  const [open, setOpen] = useState<'edit' | 'task' | 'lost' | null>(null)
  const [confirm, ask] = useConfirm()
  const q = useQuery({ queryKey: ['deal', id], queryFn: () => api.get<{ deal: Deal; activities: Activity[] }>(`/deals/${id}`) })
  const change = useAction((v: Partial<Deal>) => api.patch(`/deals/${id}`, v), { done: 'Deal updated', then: () => setOpen(null) })
  const remove = useAction(() => api.del(`/deals/${id}`), { then: () => navigate('/deals') })
  return (
    <Load q={q}>{({ deal: d, activities }) => (
      <>
        <PageHead back={<Link className="back" to="/deals"><ChevronLeft size={16} /> Deals</Link>} title={d.title} sub={<><Link to={`/customers/${d.contact_id}`}>{d.contact_name}</Link> · {money(d.value_minor)}</>}>
          <Button icon={<Pencil size={18} />} onClick={() => setOpen('edit')}>Edit</Button>
          <Link className="btn" to={`/billing/new?contact=${d.contact_id}&deal=${d.id}&kind=quote`}>Create quote</Link>
          {d.status === 'open' ? <><Button onClick={() => setOpen('lost')}>Lost</Button><Button kind="primary" busy={change.isPending} onClick={() => change.mutate({ status: 'won' })}>Won</Button></> : <Button onClick={() => change.mutate({ status: 'open' })}>Reopen</Button>}
        </PageHead>
        <div className="grid2">
          <div className="stack"><section className="card"><LogForm links={{ deal_id: d.id, contact_id: d.contact_id }} /></section><section className="card"><h2>History</h2><Timeline items={activities} /></section></div>
          <div className="stack">
            <section className="card stack">
              {d.status === 'open' ? <Select label="Stage" value={d.stage} disabled={change.isPending} onChange={(e) => change.mutate({ stage: e.target.value })}>{[...new Set([...org.settings.stages, d.stage])].map((s) => <option key={s}>{s}</option>)}</Select> : <div><Badge value={d.status} /> {d.lost_reason}</div>}
              {d.expected_close && <p>Expected close: {day(d.expected_close)}</p>}
              {org.settings.deal_fields.filter((f) => d.custom[f.key] != null && d.custom[f.key] !== '').map((f) => <p key={f.key}><span className="muted">{f.label}: </span>{f.type === 'date' ? day(String(d.custom[f.key])) : String(d.custom[f.key])}</p>)}
              <div className="row"><Button onClick={() => setOpen('task')}>Add task</Button>{can('manager') && <Button kind="ghost" onClick={() => ask({ title: 'Delete this deal?', text: 'Its history will be deleted too. This cannot be undone.', action: 'Delete', run: () => remove.mutate() })}>Delete</Button>}</div>
            </section>
            {d.status === 'open' && <section className="card"><h2>Why this score</h2><Score d={d} /><ul className="list" style={{ marginTop: 12 }}>{d.reasons.map((r) => <li key={r.text}><div className="item" style={{ minHeight: 42 }}><span className="grow">{r.text}</span><span className="num">{r.points > 0 ? '+' : '−'}{Math.abs(r.points)}</span></div></li>)}</ul></section>}
          </div>
        </div>
        {open === 'edit' && <DealForm deal={d} onClose={() => setOpen(null)} />}
        {open === 'task' && <NewTask links={{ deal_id: d.id, contact_id: d.contact_id }} onClose={() => setOpen(null)} />}
        {open === 'lost' && <Modal title="Why was it lost?" onClose={() => setOpen(null)}><Form onSubmit={(v) => change.mutate({ status: 'lost', lost_reason: v.reason })}><Input label="Reason" name="reason" list="reasons" required autoFocus /><datalist id="reasons">{['Price', 'Chose a competitor', 'No response', 'Postponed', 'Not available'].map((r) => <option key={r} value={r} />)}</datalist><footer><Button kind="primary" type="submit" busy={change.isPending}>Mark lost</Button></footer></Form></Modal>}
        {confirm}
      </>
    )}</Load>
  )
}
