import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { Link, useParams } from 'react-router-dom'
import { api } from '../lib/api'
import { day, money, time } from '../lib/format'
import type { Invoice } from '../lib/types'
import { Area, Badge, Button, Form, Input, Load, Tabs, useAction } from '../ui'
import { Lines, Totals } from './Billing'

export function Enquiry() {
  const { slug } = useParams()
  const [tab, setTab] = useState<'leads' | 'tickets'>('leads')
  const [sent, setSent] = useState<{ token?: string; number?: number } | null>(null)
  const q = useQuery({ queryKey: ['public', slug], queryFn: () => api.get<{ name: string; phone: string | null }>(`/public/${slug}`) })
  const send = useAction((v: Record<string, string>) => api.post<{ token?: string; number?: number }>(`/public/${slug}/${tab}`, { ...v, consent: v.consent === 'on' }), { then: setSent })
  return <div className="public"><div><Load q={q} rows={3}>{(b) => <>
    <div><h1>{b.name}</h1><p className="muted">Tell us what you need and we will get back to you.</p></div>
    <div className="card">{sent ? <div className="stack" role="status"><h2>Thank you. We have received your {tab === 'leads' ? 'enquiry' : `request #${sent.number}`}.</h2>{sent.token && <Link to={`/t/${sent.token}`}>Follow your request here</Link>}<Button onClick={() => setSent(null)}>Send another</Button></div> : <>
      <Tabs value={tab} onChange={setTab} items={[['leads', 'New enquiry'], ['tickets', 'I need help']]} />
      <Form key={tab} onSubmit={(v) => send.mutate(v)}>
        <Input label="Your name" name="name" required minLength={2} autoComplete="name" /><Input label="Mobile number" name="phone" type="tel" required autoComplete="tel" />
        {tab === 'tickets' && <Input label="What is it about?" name="subject" required minLength={2} />}
        <Area label={tab === 'leads' ? 'What are you looking for?' : 'What happened?'} name="message" required minLength={2} />
        <div hidden><input name="website" tabIndex={-1} autoComplete="off" /></div>
        <label className="check"><input type="checkbox" name="consent" /><span>{b.name} may contact me on this number about offers and updates</span></label>
        <Button kind="primary" type="submit" busy={send.isPending}>Send</Button>
      </Form></>}</div></>}</Load></div></div>
}

export function Track() {
  const { token } = useParams()
  const [n, reset] = useState(0)
  const q = useQuery({ queryKey: ['track', token], refetchInterval: 20_000, queryFn: () => api.get<{ business: string; number: number; subject: string; status: string; messages: { id: string; author: string; name: string | null; body: string; at: string }[] }>(`/public/tickets/${token}`) })
  const send = useAction((v: Record<string, string>) => api.post(`/public/tickets/${token}/messages`, v), { done: 'Message sent', then: () => reset(n + 1) })
  return <div className="public"><div><Load q={q} rows={3}>{(t) => <>
    <div><p className="muted">{t.business}</p><h1>#{t.number} {t.subject}</h1><Badge value={t.status} label={{ open: 'We are looking into it', pending: 'We have replied', resolved: 'Resolved' }[t.status]} /></div>
    <div className="thread">{t.messages.map((m) => <div key={m.id} className={`bubble pre ${m.author === 'customer' ? 'mine' : ''}`}><small>{m.author === 'customer' ? 'You' : t.business} · {time(m.at)}</small>{m.body}</div>)}</div>
    <div className="card"><Form key={n} onSubmit={(v) => send.mutate(v)}><Area label={t.status === 'resolved' ? 'Still need help? Reply to reopen' : 'Add a message'} name="body" required /><Button kind="primary" type="submit" busy={send.isPending}>Send</Button></Form></div>
  </>}</Load></div></div>
}

type Party = Record<string, string | null>
interface PublicInvoice extends Omit<Invoice, 'seller'> { seller: Party; buyer: Party; upi: { link: string; qr: string } | null }
const Who = ({ p, title }: { p: Party; title: string }) => <div><small>{title}</small><p><strong>{p.company || p.name}</strong></p>{p.company && <p>{p.name}</p>}{p.address && <p className="pre">{p.address}</p>}{p.phone && <p>{p.phone}</p>}{p.gstin && <p>GSTIN {p.gstin}</p>}</div>

export function PublicBill() {
  const { token } = useParams()
  const q = useQuery({ queryKey: ['bill', token], queryFn: () => api.get<PublicInvoice>(`/public/invoices/${token}`) })
  const accept = useAction(() => api.post(`/public/invoices/${token}/accept`), { done: 'Accepted. Thank you.' })
  return <div className="public wide"><div><Load q={q}>{(i) => { const gst = !!i.seller.gstin; return <>
    <div className="row no-print"><Button onClick={() => window.print()}>Print or save as PDF</Button>{i.upi && <a className="btn primary" href={i.upi.link}>Pay {money(i.total_minor - i.paid_minor, i.currency)} by UPI</a>}{i.kind === 'quote' && i.status === 'issued' && <Button kind="primary" busy={accept.isPending} onClick={() => accept.mutate()}>Accept quotation</Button>}</div>
    <article className="paper">
      <div className="row spread" style={{ alignItems: 'flex-start' }}><Who p={i.seller} title="From" /><div className="num"><h1>{i.kind === 'quote' ? 'Quotation' : gst ? 'Tax invoice' : 'Invoice'}</h1><p>{i.number}</p><p>{day(i.issue_date)}</p>{i.due_date && <p>{i.kind === 'quote' ? 'Valid until' : 'Due'} {day(i.due_date)}</p>}{['paid', 'cancelled', 'accepted'].includes(i.status) && <Badge value={i.status} />}</div></div>
      <div className="row spread" style={{ alignItems: 'flex-start' }}><Who p={i.buyer} title="Bill to" />{i.place_of_supply && gst && <div><small>Place of supply</small><p>{i.place_of_supply}</p></div>}</div>
      <Lines lines={i.lines} currency={i.currency} />
      <div className="row spread" style={{ alignItems: 'flex-start' }}>{i.upi ? <div><img alt="UPI QR code for this payment" width={160} height={160} src={`data:image/svg+xml;utf8,${encodeURIComponent(i.upi.qr)}`} /><br /><small>Scan with any UPI app</small></div> : <span />}<Totals i={i} /></div>
      {i.notes && <p className="pre">{i.notes}</p>}
    </article></> }}</Load></div></div>
}
