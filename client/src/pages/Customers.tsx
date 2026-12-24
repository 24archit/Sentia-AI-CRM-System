import { useInfiniteQuery, useQuery } from '@tanstack/react-query'
import { ChevronLeft, Download, MessageCircle, Pencil, Phone, Plus, Search, Upload, Users } from 'lucide-react'
import { useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, download } from '../lib/api'
import { ago, day, money, whatsapp } from '../lib/format'
import { useSession } from '../lib/session'
import type { Activity, Contact, Deal, Page } from '../lib/types'
import { Area, Badge, Button, Empty, Form, Input, Load, Modal, PageHead, Select, useAction, useConfirm, useDebounced, useToast } from '../ui'
import { DealForm } from './Deals'
import { NewTask } from './Home'

export const useStates = () => useQuery({ queryKey: ['meta'], queryFn: () => api.get<{ states: { code: string; name: string }[]; industries: { key: string; label: string }[] }>('/meta'), staleTime: Infinity }).data?.states ?? []

export function ContactForm({ contact, onClose, onSaved }: { contact?: Contact; onClose: () => void; onSaved?: (c: Contact) => void }) {
  const states = useStates()
  const { org } = useSession()
  const save = useAction((v: Record<string, string>) => {
    const { tags, consent, ...rest } = v
    const body = { ...rest, source: contact?.source ?? 'manual', custom: contact?.custom ?? {}, tags: tags.split(',').map((t) => t.trim()).filter(Boolean), consent: consent === 'on' }
    return contact ? api.put<Contact>(`/contacts/${contact.id}`, body) : api.post<Contact>('/contacts', body)
  }, { done: 'Customer saved', then: (c) => { onSaved?.(c); onClose() } })
  return (
    <Modal title={contact ? 'Edit customer' : 'New customer'} onClose={onClose}>
      <Form onSubmit={(v) => save.mutate(v)}>
        <Input label="Name" name="name" required defaultValue={contact?.name} autoFocus />
        <div className="two">
          <Input label="Mobile" name="phone" type="tel" defaultValue={contact?.phone ?? ''} />
          <Input label="Email" name="email" type="email" defaultValue={contact?.email ?? ''} />
          <Input label="Company" name="company" defaultValue={contact?.company ?? ''} />
          {org.country === 'IN' && <><Input label="GSTIN" name="gstin" defaultValue={contact?.gstin ?? ''} maxLength={15} />
            <Select label="State" name="state_code" key={states.length} defaultValue={contact?.state_code ?? ''} hint="Decides CGST and SGST, or IGST"><option value="">Same as mine</option>{states.map((s) => <option key={s.code} value={s.code}>{s.name}</option>)}</Select></>}
          <Input label="Tags" name="tags" defaultValue={contact?.tags.join(', ')} placeholder="vip, wholesale" />
        </div>
        <Area label="Address" name="address" rows={2} defaultValue={contact?.address ?? ''} />
        <Area label="Notes" name="notes" rows={3} defaultValue={contact?.notes ?? ''} />
        <label className="check"><input type="checkbox" name="consent" defaultChecked={!!contact?.consent_at} /><span>They agreed to receive messages from us</span></label>
        <footer><Button onClick={onClose}>Cancel</Button><Button kind="primary" type="submit" busy={save.isPending}>Save</Button></footer>
      </Form>
    </Modal>
  )
}

export function ContactPicker({ value, onPick }: { value?: string | null; onPick: (c: Contact) => void }) {
  const [q, setQ] = useState('')
  const [picked, setPicked] = useState<Contact | null>(null)
  const [adding, setAdding] = useState(false)
  const term = useDebounced(q)
  const found = useQuery({ queryKey: ['contacts', 'pick', term], queryFn: () => api.get<Page<Contact>>(`/contacts?limit=6&q=${encodeURIComponent(term)}`) })
  const current = useQuery({ queryKey: ['contact', value], queryFn: () => api.get<{ contact: Contact }>(`/contacts/${value}`), enabled: !!value && !picked }).data?.contact
  const shown = picked ?? current
  const pick = (c: Contact) => { setPicked(c); setQ(''); onPick(c) }
  return (
    <div className="field"><label htmlFor="pick-contact">Customer</label>
      <input id="pick-contact" value={q} onChange={(e) => setQ(e.target.value)} placeholder={shown ? `${shown.name}${shown.phone ? ` · ${shown.phone}` : ''}` : 'Search by name or mobile'} autoComplete="off" />
      {(q || !shown) && <ul className="list">{found.data?.items.map((c) => <li key={c.id}><button type="button" className="item" onClick={() => pick(c)}><span className="grow"><strong>{c.name}</strong><span>{c.phone ?? c.email ?? c.company}</span></span></button></li>)}
        <li><button type="button" className="item" onClick={() => setAdding(true)}><Plus size={18} /> Add a new customer</button></li></ul>}
      {adding && <ContactForm onClose={() => setAdding(false)} onSaved={pick} />}
    </div>
  )
}

export function Customers() {
  const { can } = useSession()
  const [q, setQ] = useState('')
  const [adding, setAdding] = useState(false)
  const [report, setReport] = useState<{ added: number; skipped: number; failed: number; errors: { row: number; problem: string }[] } | null>(null)
  const file = useRef<HTMLInputElement>(null)
  const navigate = useNavigate()
  const term = useDebounced(q)
  const list = useInfiniteQuery({ queryKey: ['contacts', term], initialPageParam: '', queryFn: ({ pageParam }: { pageParam: string }) => api.get<Page<Contact>>(`/contacts?q=${encodeURIComponent(term)}${pageParam && `&cursor=${pageParam}`}`), getNextPageParam: (p) => p.next ?? undefined })
  const load = useAction((f: File) => { const d = new FormData(); d.append('file', f); return api.post<NonNullable<typeof report>>('/contacts/import', d) }, { then: setReport })
  const toast = useToast()
  return (
    <>
      <PageHead title="Customers">
        {can('manager') && <><Button icon={<Upload size={18} />} busy={load.isPending} onClick={() => file.current?.click()}>Import CSV</Button>
          <Button icon={<Download size={18} />} onClick={() => download('/contacts/export', 'contacts.csv').catch((e) => toast(e.message, true))}>Export</Button></>}
        <Button kind="primary" icon={<Plus size={18} />} onClick={() => setAdding(true)}>New customer</Button>
      </PageHead>
      <input ref={file} hidden type="file" accept=".csv" onChange={(e) => { const f = e.target.files?.[0]; if (f) load.mutate(f); e.target.value = '' }} />
      <div className="search" style={{ marginBottom: 14 }}><Search size={18} /><input aria-label="Search customers" placeholder="Name, company, mobile or email" value={q} onChange={(e) => setQ(e.target.value)} /></div>
      <Load q={list}>{(d) => { const items = d.pages.flatMap((p) => p.items); return items.length ? (
        <><ul className="list">{items.map((c) => <li key={c.id}><Link className="item" to={`/customers/${c.id}`}><span className="grow"><strong>{c.name}</strong><span>{[c.company, c.phone, c.email].filter(Boolean).join(' · ') || 'No contact details'}</span></span>{c.tags.slice(0, 2).map((t) => <Badge key={t} value={t} label={t} />)}</Link></li>)}</ul>
          {list.hasNextPage && <Button className="grow" busy={list.isFetchingNextPage} onClick={() => list.fetchNextPage()}>Show more</Button>}</>
      ) : <Empty icon={<Users size={28} />} title={term ? 'No customer matches' : 'No customers yet'}>{!term && <p>Add one, or import a CSV with Name, Mobile and Email columns.</p>}</Empty> }}</Load>
      {adding && <ContactForm onClose={() => setAdding(false)} onSaved={(c) => navigate(`/customers/${c.id}`)} />}
      {report && <Modal title="Import finished" onClose={() => setReport(null)}><p>{report.added} added, {report.skipped} already existed, {report.failed} could not be read.</p>{report.errors.length > 0 && <div className="table-wrap"><table><thead><tr><th>Row</th><th>Problem</th></tr></thead><tbody>{report.errors.map((e) => <tr key={e.row}><td>{e.row}</td><td>{e.problem}</td></tr>)}</tbody></table></div>}</Modal>}
    </>
  )
}

export function Timeline({ items }: { items: Activity[] }) {
  if (!items.length) return <Empty title="Nothing recorded yet" />
  return <ul className="list">{items.map((a) => <li key={a.id}><div className="item"><span className="grow"><strong>{a.title}</strong>{a.body && a.body !== a.title && <span className="pre">{a.body}</span>}<small>{a.kind === 'system' ? '' : `${a.kind[0].toUpperCase()}${a.kind.slice(1)} · `}{ago(a.created_at)} · {a.created_by}</small></span></div></li>)}</ul>
}
export function LogForm({ links }: { links: { contact_id?: string; deal_id?: string } }) {
  const [n, reset] = useState(0)
  const add = useAction((v: Record<string, string>) => api.post('/activities', { kind: v.kind, title: v.text.slice(0, 120), body: v.text, ...links }), { done: 'Saved', then: () => reset(n + 1) })
  return <Form key={n} onSubmit={(v) => add.mutate(v)}><Area label="What happened?" name="text" rows={2} required /><div className="row"><div className="grow"><select name="kind" aria-label="Type"><option value="note">Note</option><option value="call">Call</option><option value="meeting">Meeting</option><option value="whatsapp">WhatsApp</option><option value="email">Email</option></select></div><Button type="submit" busy={add.isPending}>Save</Button></div></Form>
}

interface Detail { contact: Contact; deals: Deal[]; activities: Activity[]; tickets: { id: string; number: number; subject: string; status: string }[]; invoices: { id: string; kind: string; number: string | null; status: string; total_minor: number; paid_minor: number }[] }
export function Customer() {
  const { id } = useParams()
  const { can } = useSession()
  const navigate = useNavigate()
  const [open, setOpen] = useState<'edit' | 'deal' | 'task' | null>(null)
  const [confirm, ask] = useConfirm()
  const q = useQuery({ queryKey: ['contact', id], queryFn: () => api.get<Detail>(`/contacts/${id}`) })
  const remove = useAction(() => api.del(`/contacts/${id}`), { done: 'Customer deleted', then: () => navigate('/customers') })
  return (
    <Load q={q}>{({ contact: c, ...d }) => (
      <>
        <PageHead back={<Link className="back" to="/customers"><ChevronLeft size={16} /> Customers</Link>} title={c.name} sub={[c.company, c.email, c.address].filter(Boolean).join(' · ')}>
          {c.phone && <><a className="btn" href={`tel:${c.phone}`}><Phone size={18} /> Call</a><a className="btn" href={whatsapp(c.phone)} target="_blank" rel="noreferrer"><MessageCircle size={18} /> WhatsApp</a></>}
          <Button icon={<Pencil size={18} />} onClick={() => setOpen('edit')}>Edit</Button>
          <Button kind="primary" icon={<Plus size={18} />} onClick={() => setOpen('deal')}>Deal</Button>
        </PageHead>
        <div className="grid2">
          <div className="stack">
            <section className="card"><LogForm links={{ contact_id: c.id }} /></section>
            <section className="card"><h2>History</h2><Timeline items={d.activities} /></section>
          </div>
          <div className="stack">
            <section className="card"><h2>Deals</h2>{d.deals.length ? <ul className="list">{d.deals.map((x) => <li key={x.id}><Link className="item" to={`/deals/${x.id}`}><span className="grow"><strong>{x.title}</strong><span>{money(x.value_minor)} · {x.stage}</span></span><Badge value={x.status} /></Link></li>)}</ul> : <p className="muted">No deals yet.</p>}</section>
            <section className="card"><h2>Quotes and invoices</h2>{d.invoices.length ? <ul className="list">{d.invoices.map((x) => <li key={x.id}><Link className="item" to={`/billing/${x.id}`}><span className="grow"><strong>{x.number ?? 'Draft'}</strong><span>{money(x.total_minor)}</span></span><Badge value={x.status} /></Link></li>)}</ul> : <Link to={`/billing/new?contact=${c.id}`}>Create a quote or invoice</Link>}</section>
            {d.tickets.length > 0 && <section className="card"><h2>Tickets</h2><ul className="list">{d.tickets.map((x) => <li key={x.id}><Link className="item" to={`/support/${x.id}`}><span className="grow"><strong>#{x.number} {x.subject}</strong></span><Badge value={x.status} /></Link></li>)}</ul></section>}
            <section className="card stack"><h2>Details</h2>{c.notes && <p className="pre">{c.notes}</p>}<small>{c.consent_at ? `Agreed to messages on ${day(c.consent_at)}` : 'No consent to messages recorded'}. Source: {c.source}.</small><div className="row"><Button onClick={() => setOpen('task')}>Add task</Button>{can('manager') && <Button kind="ghost" onClick={() => ask({ title: `Delete ${c.name}?`, text: 'Their deals and history will be deleted too. This cannot be undone.', action: 'Delete', run: () => remove.mutate() })}>Delete</Button>}</div></section>
          </div>
        </div>
        {open === 'edit' && <ContactForm contact={c} onClose={() => setOpen(null)} />}
        {open === 'deal' && <DealForm contactId={c.id} onClose={() => setOpen(null)} />}
        {open === 'task' && <NewTask links={{ contact_id: c.id }} onClose={() => setOpen(null)} />}
        {confirm}
      </>
    )}</Load>
  )
}
