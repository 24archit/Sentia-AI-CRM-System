import { useQuery } from '@tanstack/react-query'
import { CheckSquare } from 'lucide-react'
import { useState } from 'react'
import { Link } from 'react-router-dom'
import { api } from '../lib/api'
import { ago } from '../lib/format'
import { useSession } from '../lib/session'
import type { Approval, Page } from '../lib/types'
import { Area, Badge, Button, Empty, Load, PageHead, Tabs, useAction, useToast } from '../ui'

const AGENTS: Record<string, string> = { follow_up: 'Follow-up agent', collections: 'Collections agent', support: 'Support agent', sales: 'Sales agent', writer: 'Document writer' }
const VERB: Record<string, string> = { send_message: 'Approve and open WhatsApp', reply_ticket: 'Approve and send', publish_document: 'Publish', create_quote: 'Create draft quote', move_deal: 'Move deal', create_task: 'Add task', add_note: 'Save note' }
const TEXT: Record<string, string> = { send_message: 'body', reply_ticket: 'body', publish_document: 'markdown', add_note: 'text' }

export function ApprovalCard({ a }: { a: Approval }) {
  const field = TEXT[a.action]
  const [text, setText] = useState<string>(field ? a.payload[field] : '')
  const toast = useToast()
  const approve = useAction(async () => {
    // Opened before waiting on the server, or phones block it as a pop-up.
    const tab = a.action === 'send_message' ? window.open('', '_blank') : null
    try {
      const r = await api.post<Approval>(`/approvals/${a.id}/approve`, { payload_hash: a.payload_hash, ...(field && text !== a.payload[field] ? { payload: { ...a.payload, [field]: text } } : {}) })
      if (r.status === 'failed') throw new Error(r.result?.error ?? 'This could not be done')
      if (r.result?.open_url) { if (tab) tab.location.href = r.result.open_url; else window.location.href = r.result.open_url } else toast('Done')
      return r
    } catch (e) { tab?.close(); throw e }
  })
  const reject = useAction(() => api.post(`/approvals/${a.id}/reject`), { done: 'Dismissed' })
  const p = a.payload
  return (
    <article className="card stack">
      <div className="row spread"><div className="grow"><h2>{a.title}</h2><small>{AGENTS[a.agent] ?? a.agent} · {ago(a.created_at)}{a.reason && ` · ${a.reason}`}</small></div></div>
      {field ? <Area label={a.action === 'publish_document' ? 'Document' : 'Message'} value={text} onChange={(e) => setText(e.target.value)} rows={a.action === 'publish_document' ? 12 : 5} /> : <p>{[p.title, p.due_on && `Due ${p.due_on}`, p.stage && `New stage: ${p.stage}`, p.status && `New status: ${p.status}`, p.lines && `${p.lines.length} item(s) at your catalogue prices`, p.notes].filter(Boolean).join('. ')}</p>}
      <div className="row">
        <Button kind="primary" busy={approve.isPending} disabled={!!field && !text.trim()} onClick={() => approve.mutate()}>{VERB[a.action] ?? 'Approve'}</Button>
        <Button busy={reject.isPending} onClick={() => reject.mutate()}>Dismiss</Button>
        {p.ticket_id && <Link to={`/support/${p.ticket_id}`}>View ticket</Link>}{p.deal_id && <Link to={`/deals/${p.deal_id}`}>View deal</Link>}{p.contact_id && <Link to={`/customers/${p.contact_id}`}>View customer</Link>}
      </div>
    </article>
  )
}

export function Approvals() {
  const { can } = useSession()
  const [tab, setTab] = useState<'pending' | 'decided'>('pending')
  const q = useQuery({ queryKey: ['approvals', tab], queryFn: () => api.get<Page<Approval>>(`/approvals?status=${tab}`) })
  const run = useAction(() => api.post('/agents/run-daily'), { done: 'Agents are checking deals and invoices. New drafts appear here shortly.' })
  return (
    <>
      <PageHead title="Approvals" sub="Agents prepare the work. Nothing reaches a customer until you approve it.">{can('manager') && <Button busy={run.isPending} onClick={() => run.mutate()}>Check for follow-ups now</Button>}</PageHead>
      <Tabs value={tab} onChange={setTab} items={[['pending', 'Waiting'], ['decided', 'History']]} />
      <Load q={q}>{(d) => !d.items.length ? <Empty icon={<CheckSquare size={28} />} title={tab === 'pending' ? 'You are all caught up' : 'No history yet'} />
        : tab === 'pending' ? <div className="stack">{d.items.map((a) => <ApprovalCard key={a.id} a={a} />)}</div>
          : <ul className="list">{d.items.map((a) => <li key={a.id}><div className="item"><span className="grow"><strong>{a.title}</strong><span>{[AGENTS[a.agent] ?? a.agent, a.automatic && 'ran automatically', a.edited && 'edited before approval', a.result?.error].filter(Boolean).join(' · ')}</span></span><small>{ago(a.decided_at ?? a.created_at)}</small><Badge value={a.status} /></div></li>)}</ul>}</Load>
    </>
  )
}
