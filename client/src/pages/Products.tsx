import { useQuery } from '@tanstack/react-query'
import { Package, Plus, Search } from 'lucide-react'
import { useState } from 'react'
import { api } from '../lib/api'
import { money, toMinor } from '../lib/format'
import { useSession } from '../lib/session'
import type { Page, Product } from '../lib/types'
import { Area, Button, Empty, Form, Input, Load, Modal, PageHead, Select, useAction, useDebounced } from '../ui'

function ProductForm({ product: p, onClose }: { product?: Product; onClose: () => void }) {
  const { org, can } = useSession()
  const india = org.country === 'IN'
  const save = useAction((v: Record<string, string>) => {
    const { price, stock, gst_rate, active, ...rest } = v
    const body = { ...rest, price_minor: toMinor(price), stock: stock ? Number(stock) : null, gst_rate: Number(gst_rate || 0), active: active === 'on' }
    return p ? api.put(`/products/${p.id}`, body) : api.post('/products', body)
  }, { done: 'Saved', then: onClose })
  const remove = useAction(() => api.del(`/products/${p!.id}`), { done: 'Deleted', then: onClose })
  return (
    <Modal title={p ? 'Edit item' : 'New item'} onClose={onClose}><Form onSubmit={(v) => save.mutate(v)}>
      <Input label="Name" name="name" required defaultValue={p?.name} autoFocus />
      <div className="two">
        <Input label={`Price before tax (${org.currency})`} name="price" inputMode="decimal" pattern="[0-9,]*\.?[0-9]{0,2}" required defaultValue={p ? p.price_minor / 100 : ''} />
        <Input label="Unit" name="unit" required defaultValue={p?.unit ?? 'pcs'} />
        <Select label="Type" name="kind" defaultValue={p?.kind ?? 'goods'}><option value="goods">Goods</option><option value="service">Service</option></Select>
        <Input label={india ? 'GST %' : 'Tax %'} name="gst_rate" type="number" min={0} max={100} step="any" list="gst" defaultValue={p?.gst_rate ?? (india ? 18 : 0)} />
        {india && <><datalist id="gst">{[0, 5, 18, 40].map((r) => <option key={r} value={r} />)}</datalist><Input label="HSN or SAC" name="hsn" pattern="\d{4,8}" title="4 to 8 digits" defaultValue={p?.hsn ?? ''} /></>}
        <Input label="Code" name="sku" defaultValue={p?.sku ?? ''} />
        <Input label="In stock" name="stock" type="number" min={0} defaultValue={p?.stock ?? ''} hint="Leave empty if you do not track it" />
      </div>
      <Area label="Description" name="description" rows={3} defaultValue={p?.description ?? ''} hint="The assistant uses this when answering customers" />
      <label className="check"><input type="checkbox" name="active" defaultChecked={p?.active ?? true} /><span>Available for sale</span></label>
      <footer>{p && can('manager') && <Button kind="ghost" busy={remove.isPending} onClick={() => remove.mutate()}>Delete</Button>}<Button kind="primary" type="submit" busy={save.isPending}>Save</Button></footer>
    </Form></Modal>
  )
}

export function Products() {
  const [q, setQ] = useState('')
  const [edit, setEdit] = useState<Product | true | null>(null)
  const term = useDebounced(q)
  const list = useQuery({ queryKey: ['products', term], queryFn: () => api.get<Page<Product>>(`/products?q=${encodeURIComponent(term)}`) })
  return (
    <>
      <PageHead title="Products and services" sub="Quotes, invoices and the assistant always use these prices."><Button kind="primary" icon={<Plus size={18} />} onClick={() => setEdit(true)}>New item</Button></PageHead>
      <div className="search" style={{ marginBottom: 14 }}><Search size={18} /><input aria-label="Search items" placeholder="Name or code" value={q} onChange={(e) => setQ(e.target.value)} /></div>
      <Load q={list}>{(d) => d.items.length ? <ul className="list">{d.items.map((p) => <li key={p.id}><button type="button" className="item" onClick={() => setEdit(p)}><span className="grow"><strong>{p.name}{!p.active && <span className="muted"> (not for sale)</span>}</strong><span>{[p.sku, `${p.gst_rate}% tax`, p.stock != null && `${p.stock} in stock`].filter(Boolean).join(' · ')}</span></span><span className="num">{money(p.price_minor)}<small> / {p.unit}</small></span></button></li>)}</ul> : <Empty icon={<Package size={28} />} title={term ? 'Nothing matches' : 'No items yet'} />}</Load>
      {edit && <ProductForm product={edit === true ? undefined : edit} onClose={() => setEdit(null)} />}
    </>
  )
}
