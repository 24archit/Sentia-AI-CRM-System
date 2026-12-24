import { useQuery } from '@tanstack/react-query'
import { Plus } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { Bars } from '../charts'
import { api } from '../lib/api'
import { day, localDate, money } from '../lib/format'
import { useSession } from '../lib/session'
import type { Activity, Approval, Metrics, Page } from '../lib/types'
import { Button, Empty, Form, Input, Load, Modal, PageHead, useAction } from '../ui'

export function TaskRow({ t }: { t: Activity }) {
  const [ticked, setTicked] = useState(!!t.done_at) // shown at once, without waiting for the server
  const done = useAction((v: boolean) => api.patch(`/activities/${t.id}`, { done: v }))
  const toggle = () => { setTicked(!ticked); done.mutate(!ticked, { onError: () => setTicked(ticked) }) }
  const late = t.due_at && !t.done_at && new Date(t.due_at) < new Date()
  return (
    <li><label className="item"><input type="checkbox" checked={ticked} disabled={done.isPending} onChange={toggle} />
      <span className="grow"><strong>{t.title}</strong><span style={late ? { color: 'var(--bad)' } : undefined}>{[t.due_at && `${late ? 'Overdue, ' : ''}${day(t.due_at)}`, t.contact_name].filter(Boolean).join(' · ') || 'No due date'}</span></span>
    </label></li>
  )
}
export function NewTask({ onClose, links = {} }: { onClose: () => void; links?: { contact_id?: string; deal_id?: string } }) {
  const add = useAction((v: Record<string, string>) => api.post('/activities', { kind: 'task', title: v.title, due_at: v.due ? new Date(`${v.due}T10:00`).toISOString() : null, ...links }), { done: 'Task added', then: onClose })
  return <Modal title="New task" onClose={onClose}><Form onSubmit={(v) => add.mutate(v)}><Input label="What needs doing?" name="title" required autoFocus /><Input label="Due date" name="due" type="date" defaultValue={localDate()} /><footer><Button kind="primary" type="submit" busy={add.isPending}>Add task</Button></footer></Form></Modal>
}

export function Home() {
  const { user, org } = useSession()
  const [adding, setAdding] = useState(false)
  const metrics = useQuery({ queryKey: ['metrics', 30], queryFn: () => api.get<Metrics>('/metrics?days=30') })
  const tasks = useQuery({ queryKey: ['tasks'], queryFn: () => api.get<{ items: Activity[] }>('/tasks?limit=8') })
  const waiting = useQuery({ queryKey: ['approvals', 'pending'], queryFn: () => api.get<Page<Approval> & { pending: number }>('/approvals') })
  const products = useQuery({ queryKey: ['products', ''], queryFn: () => api.get<Page<unknown>>('/products') })
  const docs = useQuery({ queryKey: ['documents'], queryFn: () => api.get<Page<unknown>>('/documents') })
  const setup = [
    [!!(org.phone && org.state_code), '/settings', 'Add your business details for invoices'],
    [!products.data || products.data.items.length > 0, '/products', `Add your first ${org.settings.item_name.toLowerCase()}`],
    [!docs.data || docs.data.items.length > 0, '/knowledge', 'Upload a price list or policy so the assistant can answer from it'],
    [!metrics.data || metrics.data.business.new_contacts > 0 || metrics.data.business.open_value > 0, '/customers', 'Add or import your customers'],
  ].filter(([ok]) => !ok) as [boolean, string, string][]
  return (
    <>
      <PageHead title={`Namaste, ${user.name.split(' ')[0]}`} sub="Here is what needs you today."><Button icon={<Plus size={18} />} onClick={() => setAdding(true)}>Task</Button></PageHead>
      <Load q={metrics} rows={2}>{({ business: b }) => (
        <div className="stats">
          <Link className="stat" to="/deals"><span>Open deals</span><strong>{money(b.open_value, b.currency, true)}</strong></Link>
          <Link className="stat" to="/billing"><span>Collected, 30 days</span><strong>{money(b.collected, b.currency, true)}</strong></Link>
          <Link className="stat" to="/billing"><span>Overdue{b.overdue_count ? `, ${b.overdue_count} invoice${b.overdue_count > 1 ? 's' : ''}` : ''}</span><strong>{money(b.overdue_value, b.currency, true)}</strong></Link>
          <Link className="stat" to="/support"><span>Open tickets</span><strong>{b.open_tickets}</strong></Link>
        </div>
      )}</Load>
      <div className="grid2">
        <div className="stack">
          {setup.length > 0 && <section className="card"><h2>Finish setting up</h2><ul className="list">{setup.map(([, to, text]) => <li key={to}><Link className="item" to={to}><span className="grow">{text}</span></Link></li>)}</ul></section>}
          <section className="card"><h2>Waiting for your approval</h2>
            <Load q={waiting} rows={2}>{(d) => d.items.length ? <ul className="list">{d.items.slice(0, 5).map((a) => <li key={a.id}><Link className="item" to="/approvals"><span className="grow"><strong>{a.title}</strong><span>{a.reason}</span></span></Link></li>)}</ul> : <Empty title="Nothing waiting"><p>Follow-ups, reminders and replies drafted by your agents appear here.</p></Empty>}</Load>
          </section>
          {metrics.data && metrics.data.business.open_value > 0 && <section className="card"><h2>Pipeline by stage</h2><Bars rows={metrics.data.business.pipeline.map((p) => ({ label: p.stage, value: p.value, note: `${p.count}` }))} format={(v) => money(v, org.currency, true)} /></section>}
        </div>
        <section className="card"><h2>Tasks</h2><Load q={tasks} rows={3}>{(d) => d.items.length ? <ul className="list">{d.items.map((t) => <TaskRow key={t.id} t={t} />)}</ul> : <Empty title="No open tasks" />}</Load></section>
      </div>
      {adding && <NewTask onClose={() => setAdding(false)} />}
    </>
  )
}
