import { useQuery } from '@tanstack/react-query'
import { ChevronLeft, IndianRupee, MessageCircle, Plus, Trash2 } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Link, useNavigate, useParams, useSearchParams } from 'react-router-dom'
import { api } from '../lib/api'
import { day, localDate, money, shareUrl, toMinor, whatsapp } from '../lib/format'
import { useSession } from '../lib/session'
import type { Invoice, Line, Page, Product } from '../lib/types'
import { Area, Badge, Button, Empty, Form, Input, Load, Modal, PageHead, Select, Tabs, useAction, useConfirm, useToast } from '../ui'
import { ContactPicker, useStates } from './Customers'

const overdue = (i: Invoice) => i.kind === 'invoice' && i.status === 'issued' && !!i.due_date && i.due_date < localDate()
const Status = ({ i }: { i: Invoice }) => <Badge value={overdue(i) ? 'overdue' : i.status} label={i.status === 'issued' && !overdue(i) ? (i.kind === 'quote' ? 'Sent' : i.paid_minor > 0 ? 'Part paid' : 'Unpaid') : undefined} />

export function Billing() {
  const [kind, setKind] = useState<'invoice' | 'quote'>('invoice')
  const q = useQuery({ queryKey: ['invoices', kind], queryFn: () => api.get<Page<Invoice>>(`/invoices?kind=${kind}&limit=100`) })
  return (
    <>
      <PageHead title="Billing"><Link className="btn primary" to={`/billing/new?kind=${kind}`}><Plus size={18} /> New {kind}</Link></PageHead>
      <Tabs value={kind} onChange={setKind} items={[['invoice', 'Invoices'], ['quote', 'Quotes']]} />
      <Load q={q}>{(d) => d.items.length ? <ul className="list">{d.items.map((i) => <li key={i.id}><Link className="item" to={`/billing/${i.id}`}><span className="grow"><strong>{i.contact_name}</strong><span>{[i.number ?? 'Draft', i.due_date && i.status === 'issued' && `due ${day(i.due_date)}`].filter(Boolean).join(' · ')}</span></span><span className="num">{money(i.total_minor, i.currency)}</span><Status i={i} /></Link></li>)}</ul> : <Empty icon={<IndianRupee size={28} />} title={`No ${kind}s yet`} />}</Load>
    </>
  )
}

type Row = { product_id?: string | null; name: string; hsn: string; unit: string; qty: string; rate: string; discount: string; gst: string }
const blank = (tax: number): Row => ({ name: '', hsn: '', unit: 'pcs', qty: '1', rate: '', discount: '0', gst: String(tax) })
const fromLine = (l: Line): Row => ({ product_id: l.product_id, name: l.name, hsn: l.hsn ?? '', unit: l.unit, qty: String(l.qty), rate: String(l.rate_minor / 100), discount: String(l.discount_pct), gst: String(l.gst_rate) })

const fromProduct = (p: Product): Partial<Row> => ({ product_id: p.id, name: p.name, hsn: p.hsn ?? '', unit: p.unit, rate: String(p.price_minor / 100), gst: String(p.gst_rate) })

export function BillEditor() {
  const { id } = useParams()
  const [params] = useSearchParams()
  const existing = useQuery({ queryKey: ['invoice', id], queryFn: () => api.get<{ invoice: Invoice }>(`/invoices/${id}`), enabled: !!id })
  if (id) return <Load q={existing}>{(d) => <Editor key={id} invoice={d.invoice} />}</Load>
  return <Editor contactId={params.get('contact')} dealId={params.get('deal')} startKind={params.get('kind') === 'quote' ? 'quote' : 'invoice'} />
}

function Editor({ invoice, contactId, dealId, startKind = 'invoice' }: { invoice?: Invoice; contactId?: string | null; dealId?: string | null; startKind?: 'quote' | 'invoice' }) {
  const { org } = useSession()
  const taxed = org.country !== 'IN' || !!org.gstin
  const [kind, setKind] = useState(invoice?.kind ?? startKind)
  const [contact, setContact] = useState(invoice?.contact_id ?? contactId ?? '')
  const [rows, setRows] = useState<Row[]>(invoice ? invoice.lines.map(fromLine) : [blank(org.country === 'IN' ? 18 : 0)])
  const states = useStates()
  const navigate = useNavigate()
  const catalogue = useQuery({ queryKey: ['products', ''], queryFn: () => api.get<Page<Product>>('/products') }).data?.items
  const products = catalogue?.filter((p) => p.active) ?? []
  const set = (n: number, patch: Partial<Row>) => setRows((r) => r.map((x, i) => (i === n ? { ...x, ...patch } : x)))
  function name(n: number, value: string) {
    const p = products.find((x) => x.name === value)
    set(n, p ? fromProduct(p) : { product_id: null, name: value })
  }
  // On a slow connection an item can be typed before the price list arrives.
  useEffect(() => {
    if (catalogue) setRows((r) => r.map((x) => {
      const p = !x.product_id && !x.rate && catalogue.find((c) => c.active && c.name === x.name)
      return p ? { ...x, ...fromProduct(p) } : x
    }))
  }, [catalogue])
  const estimate = rows.reduce((s, r) => s + toMinor(r.rate) * Number(r.qty || 0) * (1 - Number(r.discount || 0) / 100) * (1 + (taxed ? Number(r.gst || 0) : 0) / 100), 0)
  const save = useAction((v: Record<string, string>) => {
    const body = { kind, contact_id: contact, deal_id: invoice?.deal_id ?? dealId ?? null, due_date: v.due || null, place_of_supply: v.state || null, notes: v.notes,
      lines: rows.map((r) => ({ product_id: r.product_id ?? null, name: r.name, hsn: r.hsn || null, unit: r.unit || 'pcs', qty: Number(r.qty), rate_minor: toMinor(r.rate), discount_pct: Number(r.discount || 0), gst_rate: Number(r.gst || 0) })) }
    return invoice ? api.put<Invoice>(`/invoices/${invoice.id}`, body) : api.post<Invoice>('/invoices', body)
  }, { done: 'Draft saved', then: (i) => navigate(`/billing/${i.id}`, { replace: true }) })
  return (
    <>
      <PageHead back={<Link className="back" to="/billing"><ChevronLeft size={16} /> Billing</Link>} title={invoice ? 'Edit draft' : `New ${kind}`} />
      {!taxed && <p className="note" style={{ marginBottom: 14 }}>Add your GSTIN in <Link to="/settings">Settings</Link> to charge GST. Until then no tax is added.</p>}
      <Form onSubmit={(v) => save.mutate(v)}>
        <section className="card form">
          {!invoice && <Tabs value={kind} onChange={setKind} items={[['invoice', 'Invoice'], ['quote', 'Quote']]} />}
          <ContactPicker value={contact} onPick={(c) => setContact(c.id)} />
          <div className="two"><Input label={kind === 'quote' ? 'Valid until' : 'Due date'} name="due" type="date" min={localDate()} defaultValue={invoice?.due_date ?? localDate(new Date(Date.now() + 15 * 864e5))} />
            {org.country === 'IN' && <Select label="Place of supply" name="state" key={states.length} defaultValue={invoice?.place_of_supply ?? ''}><option value="">Customer's state</option>{states.map((s) => <option key={s.code} value={s.code}>{s.name}</option>)}</Select>}</div>
        </section>
        <section className="card stack"><h2>Items</h2>
          <datalist id="products">{products.map((p) => <option key={p.id} value={p.name} />)}</datalist>
          {rows.map((r, n) => (
            <fieldset key={n} style={{ border: 0, padding: '0 0 14px', borderBottom: '1px solid var(--line)' }} className="form">
              <div className="row" style={{ alignItems: 'end' }}><div className="grow"><Input label={`Item ${n + 1}`} list="products" required value={r.name} onChange={(e) => name(n, e.target.value)} /></div>
                <Button kind="ghost" icon={<Trash2 size={18} />} aria-label={`Remove item ${n + 1}`} disabled={rows.length === 1} onClick={() => setRows(rows.filter((_, i) => i !== n))} /></div>
              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(110px, 1fr))', gap: 10 }}>
                <Input label="Quantity" type="number" min="0.001" step="any" required value={r.qty} onChange={(e) => set(n, { qty: e.target.value })} />
                <Input label="Rate" inputMode="decimal" pattern="[0-9,]*\.?[0-9]{0,2}" required value={r.rate} onChange={(e) => set(n, { rate: e.target.value })} />
                <Input label="Discount %" type="number" min={0} max={100} step="any" value={r.discount} onChange={(e) => set(n, { discount: e.target.value })} />
                {taxed && <Input label={org.country === 'IN' ? 'GST %' : 'Tax %'} type="number" min={0} max={100} step="any" value={r.gst} onChange={(e) => set(n, { gst: e.target.value })} />}
                {org.country === 'IN' && <Input label="HSN or SAC" pattern="\d{4,8}" title="4 to 8 digits" value={r.hsn} onChange={(e) => set(n, { hsn: e.target.value })} />}
              </div>
            </fieldset>
          ))}
          <div className="row spread"><Button icon={<Plus size={18} />} onClick={() => setRows([...rows, blank(org.country === 'IN' ? 18 : 0)])}>Add item</Button><strong>Total about {money(Math.round(estimate), org.currency)}</strong></div>
        </section>
        <section className="card"><Area label="Notes and terms" name="notes" defaultValue={invoice?.notes ?? ''} /></section>
        <footer><Button kind="primary" type="submit" busy={save.isPending} disabled={!contact}>Save draft</Button></footer>
      </Form>
    </>
  )
}

export function Totals({ i }: { i: Pick<Invoice, 'subtotal_minor' | 'cgst_minor' | 'sgst_minor' | 'igst_minor' | 'total_minor' | 'paid_minor' | 'currency'> }) {
  const tax: [string, number][] = [['CGST', i.cgst_minor], ['SGST', i.sgst_minor], [i.currency === 'INR' ? 'IGST' : 'Tax', i.igst_minor]]
  return <table className="totals"><tbody><tr><td>Subtotal</td><td className="num">{money(i.subtotal_minor, i.currency)}</td></tr>{tax.filter((t) => t[1]).map(([l, v]) => <tr key={l}><td>{l}</td><td className="num">{money(v, i.currency)}</td></tr>)}<tr><th>Total</th><th className="num">{money(i.total_minor, i.currency)}</th></tr>{i.paid_minor > 0 && <><tr><td>Paid</td><td className="num">{money(i.paid_minor, i.currency)}</td></tr><tr><th>Balance</th><th className="num">{money(i.total_minor - i.paid_minor, i.currency)}</th></tr></>}</tbody></table>
}
export const Lines = ({ lines, currency }: { lines: Line[]; currency: string }) => <div className="table-wrap"><table><thead><tr><th>Item</th><th className="num">Qty</th><th className="num">Rate</th><th className="num">Taxable</th><th className="num">Tax</th><th className="num">Amount</th></tr></thead><tbody>{lines.map((l, n) => <tr key={n}><td>{l.name}{(l.hsn || l.discount_pct > 0) && <><br /><small>{[l.hsn && `HSN/SAC ${l.hsn}`, l.discount_pct > 0 && `${l.discount_pct}% off`].filter(Boolean).join(' · ')}</small></>}</td><td className="num">{l.qty} {l.unit}</td><td className="num">{money(l.rate_minor, currency)}</td><td className="num">{money(l.taxable_minor ?? 0, currency)}</td><td className="num">{l.gst_rate}%</td><td className="num">{money(l.total_minor ?? 0, currency)}</td></tr>)}</tbody></table></div>

export function Bill() {
  const { id } = useParams()
  const { org, can } = useSession()
  const navigate = useNavigate()
  const toast = useToast()
  const [paying, setPaying] = useState(false)
  const [confirm, ask] = useConfirm()
  const q = useQuery({ queryKey: ['invoice', id], queryFn: () => api.get<{ invoice: Invoice; contact_phone: string | null; payments: { id: string; amount_minor: number; method: string; reference: string | null; paid_on: string }[] }>(`/invoices/${id}`) })
  const act = useAction((path: string) => api.post<Invoice>(`/invoices/${id}/${path}`), { done: 'Done', then: (i) => i.id !== id && navigate(`/billing/${i.id}`) })
  const remove = useAction(() => api.del(`/invoices/${id}`), { done: 'Draft deleted', then: () => navigate('/billing') })
  const pay = useAction((v: Record<string, string>) => api.post(`/invoices/${id}/payments`, { amount_minor: toMinor(v.amount), method: v.method, reference: v.reference, paid_on: v.paid_on }), { done: 'Payment recorded', then: () => setPaying(false) })
  useEffect(() => setPaying(false), [id])
  return (
    <Load q={q}>{({ invoice: i, payments, contact_phone }) => {
      const link = shareUrl(`/i/${i.share_token}`)
      const text = `Hello ${i.contact_name}, here is your ${i.kind === 'quote' ? 'quotation' : 'invoice'} ${i.number} from ${org.name} for ${money(i.total_minor, i.currency)}: ${link}`
      return (
        <>
          <PageHead back={<Link className="back" to="/billing"><ChevronLeft size={16} /> Billing</Link>} title={i.number ?? `Draft ${i.kind}`} sub={<><Link to={`/customers/${i.contact_id}`}>{i.contact_name}</Link>{i.due_date && ` · ${i.kind === 'quote' ? 'valid until' : 'due'} ${day(i.due_date)}`} <Status i={i} /></>}>
            {i.status === 'draft' ? <><Button kind="ghost" onClick={() => remove.mutate()}>Delete</Button><Link className="btn" to={`/billing/${i.id}/edit`}>Edit</Link>
              <Button kind="primary" busy={act.isPending} onClick={() => ask({ title: `Issue this ${i.kind}?`, text: 'It gets the next number in your series and can no longer be edited.', action: 'Issue', run: () => act.mutate('issue') })}>Issue</Button></>
              : <><Button onClick={() => navigator.clipboard.writeText(link).then(() => toast('Link copied'), () => toast(link))}>Copy link</Button><a className="btn" href={link} target="_blank" rel="noreferrer">View and print</a>
                {contact_phone && i.status !== 'cancelled' && <a className="btn" href={whatsapp(contact_phone, text)} target="_blank" rel="noreferrer"><MessageCircle size={18} /> WhatsApp</a>}
                {i.kind === 'quote' && ['issued', 'accepted'].includes(i.status) && <Button kind="primary" busy={act.isPending} onClick={() => act.mutate('convert')}>Make invoice</Button>}
                {i.kind === 'invoice' && i.status === 'issued' && <Button kind="primary" onClick={() => setPaying(true)}>Record payment</Button>}</>}
          </PageHead>
          <div className="stack">
            <section className="card stack"><Lines lines={i.lines} currency={i.currency} /><div style={{ marginLeft: 'auto', width: 'min(320px, 100%)' }}><Totals i={i} /></div>{i.notes && <p className="pre muted">{i.notes}</p>}</section>
            {payments.length > 0 && <section className="card"><h2>Payments</h2><ul className="list">{payments.map((p) => <li key={p.id}><div className="item"><span className="grow"><strong>{money(p.amount_minor, i.currency)}</strong><span>{[day(p.paid_on), p.method.toUpperCase(), p.reference].filter(Boolean).join(' · ')}</span></span></div></li>)}</ul></section>}
            {can('manager') && ['issued', 'accepted'].includes(i.status) && i.paid_minor === 0 && <div><Button kind="ghost" onClick={() => ask({ title: `Cancel ${i.number}?`, text: 'The number stays used, as tax rules expect. This cannot be undone.', action: 'Cancel document', run: () => act.mutate('cancel') })}>Cancel this {i.kind}</Button></div>}
          </div>
          {paying && <Modal title="Record payment" onClose={() => setPaying(false)}><Form onSubmit={(v) => pay.mutate(v)}><Input label={`Amount (${i.currency})`} name="amount" inputMode="decimal" pattern="[0-9,]*\.?[0-9]{0,2}" required defaultValue={(i.total_minor - i.paid_minor) / 100} /><div className="two"><Select label="Paid by" name="method">{[['upi', 'UPI'], ['cash', 'Cash'], ['bank', 'Bank transfer'], ['card', 'Card'], ['cheque', 'Cheque'], ['other', 'Other']].map(([k, l]) => <option key={k} value={k}>{l}</option>)}</Select><Input label="Date" name="paid_on" type="date" required max={localDate()} defaultValue={localDate()} /></div><Input label="Reference" name="reference" placeholder="UTR or cheque number" /><footer><Button kind="primary" type="submit" busy={pay.isPending}>Save payment</Button></footer></Form></Modal>}
          {confirm}
        </>
      )
    }}</Load>
  )
}
