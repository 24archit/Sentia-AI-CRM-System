import { useQuery } from '@tanstack/react-query'
import { ChevronLeft, LifeBuoy, MessageCircle, Plus, Sparkles } from 'lucide-react'
import { useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api } from '../lib/api'
import { ago, shareUrl, time, whatsapp } from '../lib/format'
import { useSession } from '../lib/session'
import type { Approval, Message, Page, Ticket } from '../lib/types'
import { Area, Badge, Button, Empty, Form, Input, Load, Modal, PageHead, Select, Tabs, useAction } from '../ui'
import { ApprovalCard } from './Approvals'
import { ContactPicker } from './Customers'

const PRIORITIES = ['urgent', 'high', 'normal', 'low']
const late = (t: Ticket) => t.status === 'open' && !!t.due_at && new Date(t.due_at) < new Date()

export function Support() {
  const { org } = useSession()
  const navigate = useNavigate()
  const [status, setStatus] = useState('active')
  const [adding, setAdding] = useState(false)
  const [contact, setContact] = useState<string | null>(null)
  const q = useQuery({ queryKey: ['tickets', status], queryFn: () => api.get<Page<Ticket>>(`/tickets?status=${status}&limit=100`), refetchInterval: 30_000 })
  const add = useAction((v: Record<string, string>) => api.post<Ticket>('/tickets', { ...v, contact_id: contact }), { done: 'Ticket created', then: (t) => navigate(`/support/${t.id}`) })
  return (
    <>
      <PageHead title="Support" sub={<>Customers can raise a ticket at <a href={`/f/${org.slug}`} target="_blank" rel="noreferrer">your help page</a>.</>}><Button kind="primary" icon={<Plus size={18} />} onClick={() => setAdding(true)}>New ticket</Button></PageHead>
      <Tabs value={status} onChange={setStatus} items={[['active', 'All open'], ['open', 'Needs reply'], ['pending', 'Waiting for customer'], ['resolved', 'Resolved']]} />
      <Load q={q}>{(d) => d.items.length ? <ul className="list">{d.items.map((t) => <li key={t.id}><Link className="item" to={`/support/${t.id}`}><span className="grow"><strong>#{t.number} {t.subject}</strong><span>{[t.contact_name, t.category, ago(t.created_at)].filter(Boolean).join(' · ')}</span></span>{late(t) ? <Badge value="overdue" /> : ['urgent', 'high'].includes(t.priority) && <Badge value={t.priority} />}</Link></li>)}</ul> : <Empty icon={<LifeBuoy size={28} />} title="No tickets here" />}</Load>
      {adding && <Modal title="New ticket" onClose={() => setAdding(false)}><ContactPicker onPick={(c) => setContact(c.id)} /><Form onSubmit={(v) => add.mutate(v)}><Input label="Subject" name="subject" required minLength={2} /><Area label="What did the customer say?" name="body" required minLength={2} /><div className="two"><Select label="Came by" name="channel">{[['phone', 'Phone'], ['whatsapp', 'WhatsApp'], ['walk-in', 'Walk-in'], ['email', 'Email'], ['manual', 'Other']].map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select><Select label="Priority" name="priority" defaultValue="normal">{PRIORITIES.map((p) => <option key={p} value={p}>{p[0].toUpperCase() + p.slice(1)}</option>)}</Select></div><footer><Button kind="primary" type="submit" busy={add.isPending}>Create ticket</Button></footer></Form></Modal>}
    </>
  )
}

export function TicketPage() {
  const { id } = useParams()
  const { org, ai_enabled } = useSession()
  const [text, setText] = useState('')
  const [internal, setInternal] = useState(false)
  const q = useQuery({ queryKey: ['ticket', id], queryFn: () => api.get<{ ticket: Ticket; messages: Message[]; contact_phone: string | null; duplicate: { id: string; number: number; subject: string } | null; drafts: Approval[] }>(`/tickets/${id}`), refetchInterval: 10_000 })
  const change = useAction((v: Partial<Ticket>) => api.patch(`/tickets/${id}`, v))
  const reply = useAction(() => api.post(`/tickets/${id}/messages`, { body: text, internal }), { done: internal ? 'Note saved' : 'Reply sent', then: () => setText('') })
  const draft = useAction(() => api.post(`/tickets/${id}/draft`), { done: 'Drafting. If your customer documents cover this, a reply appears here shortly.' })
  return (
    <Load q={q}>{({ ticket: t, messages, duplicate, drafts, contact_phone }) => (
      <>
        <PageHead back={<Link className="back" to="/support"><ChevronLeft size={16} /> Support</Link>} title={`#${t.number} ${t.subject}`} sub={t.contact_id ? <Link to={`/customers/${t.contact_id}`}>{t.contact_name}</Link> : 'No customer linked'}>
          {contact_phone && <a className="btn" target="_blank" rel="noreferrer" href={whatsapp(contact_phone, `You can follow your request #${t.number} here: ${shareUrl(`/t/${t.track_token}`)}`)}><MessageCircle size={18} /> Send tracking link</a>}
          <Button kind={t.status === 'resolved' ? 'plain' : 'primary'} busy={change.isPending} onClick={() => change.mutate({ status: t.status === 'resolved' ? 'open' : 'resolved' })}>{t.status === 'resolved' ? 'Reopen' : 'Mark resolved'}</Button>
        </PageHead>
        <div className="grid2">
          <div className="stack">
            {duplicate && <p className="note warn">This looks like the same problem as <Link to={`/support/${duplicate.id}`}>#{duplicate.number} {duplicate.subject}</Link>.</p>}
            <div className="thread">{messages.map((m) => <div key={m.id} className={`bubble pre ${m.author === 'team' ? 'mine' : ''} ${m.internal ? 'internal' : ''}`}><small>{m.author_name ?? 'Customer'} · {time(m.created_at)}{m.internal && ' · Only your team sees this'}{m.ai_drafted && ' · Drafted by AI'}</small>{m.body}</div>)}</div>
            {drafts.map((a) => <ApprovalCard key={a.id} a={a} />)}
            <section className="card"><Form onSubmit={() => reply.mutate()}><Area label={internal ? 'Private note' : 'Reply to customer'} value={text} onChange={(e) => setText(e.target.value)} required /><div className="row spread"><label className="check"><input type="checkbox" checked={internal} onChange={(e) => setInternal(e.target.checked)} /><span>Private note</span></label><div className="row">{ai_enabled && !drafts.length && t.status !== 'resolved' && <Button icon={<Sparkles size={18} />} busy={draft.isPending} onClick={() => draft.mutate()}>Draft a reply</Button>}<Button kind="primary" type="submit" busy={reply.isPending}>{internal ? 'Save note' : 'Send reply'}</Button></div></div></Form></section>
          </div>
          <section className="card stack">
            {t.summary && <p>{t.summary}</p>}
            <div className="row"><Badge value={late(t) ? 'overdue' : t.status} label={late(t) ? 'Reply overdue' : undefined} />{t.sentiment && <Badge value={t.sentiment} />}{t.language && <Badge value={t.language} />}</div>
            <Select label="Priority" value={t.priority} onChange={(e) => change.mutate({ priority: e.target.value })}>{PRIORITIES.map((p) => <option key={p} value={p}>{p[0].toUpperCase() + p.slice(1)}</option>)}</Select>
            <Select label="Category" value={t.category ?? ''} onChange={(e) => change.mutate({ category: e.target.value || null })}><option value="">Not set</option>{[...new Set([...org.settings.ticket_categories, ...(t.category ? [t.category] : [])])].map((c) => <option key={c}>{c}</option>)}</Select>
            {t.due_at && t.status === 'open' && <small>Reply due {time(t.due_at)}</small>}
          </section>
        </div>
      </>
    )}</Load>
  )
}
