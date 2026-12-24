import { useQuery } from '@tanstack/react-query'
import { useState } from 'react'
import { api, getSession, setSession } from '../lib/api'
import { shareUrl } from '../lib/format'
import { useSession } from '../lib/session'
import type { DealField, Org, Session, User } from '../lib/types'
import { Area, Badge, Button, Form, Input, Load, Modal, PageHead, Select, Tabs, useAction } from '../ui'
import { useStates } from './Customers'

const saved = (org: Org) => setSession({ ...getSession()!, org })
const AUTO: [string, string][] = [['create_task', 'Add tasks'], ['add_note', 'Save notes'], ['move_deal', 'Move deals between stages']]
const list = (v: string) => v.split('\n').map((s) => s.trim()).filter(Boolean)

export function Settings() {
  const { org, user, can } = useSession()
  const [tab, setTab] = useState<'business' | 'process' | 'team' | 'connect' | 'account'>(can('admin') ? 'business' : 'account')
  const states = useStates()
  const [secret, setSecret] = useState<{ title: string; text: string } | null>(null)
  const [inviting, setInviting] = useState(false)
  const update = useAction((v: Record<string, unknown>) => api.patch<Org>('/org', v), { done: 'Settings saved', then: saved })
  const team = useQuery({ queryKey: ['team'], queryFn: () => api.get<User[]>('/team') })
  const member = useAction(({ id, ...v }: { id: string; role?: string; active?: boolean }) => api.patch(`/team/${id}`, v), { done: 'Updated' })
  const invite = useAction((v: Record<string, string>) => api.post<{ url: string }>('/team/invites', v), { then: (r) => { setInviting(false); setSecret({ title: 'Share this link', text: shareUrl(new URL(r.url).pathname) }) } })
  const reset = useAction((id: string) => api.post<{ url: string }>(`/team/${id}/reset-link`), { then: (r) => setSecret({ title: 'Share this link. It works once, for one day.', text: shareUrl(new URL(r.url).pathname) }) })
  const key = useAction(() => api.post<{ key: string }>('/org/hook-key'), { then: (r) => setSecret({ title: 'Your new API key', text: r.key }) })
  const password = useAction((v: Record<string, string>) => api.post<Session>('/auth/password', v), { done: 'Password changed. Other devices are signed out.', then: setSession })
  const form = shareUrl(`/f/${org.slug}`)
  return (
    <>
      <PageHead title="Settings" />
      <Tabs value={tab} onChange={setTab} items={[...(can('admin') ? [['business', 'Business'], ['process', 'How we work'], ['connect', 'Get leads']] as [typeof tab, string][] : []), ['team', 'Team'], ['account', 'My account']]} />
      {tab === 'business' && <section className="card" style={{ maxWidth: 720 }}><Form onSubmit={(v) => update.mutate(v)}>
        <Input label="Business name" name="name" required defaultValue={org.name} />
        <div className="two"><Input label="Phone" name="phone" type="tel" defaultValue={org.phone ?? ''} /><Input label="Email" name="email" type="email" defaultValue={org.email ?? ''} />
          {org.country === 'IN' && <><Input label="GSTIN" name="gstin" maxLength={15} defaultValue={org.gstin ?? ''} hint="Leave empty if not registered. No GST is charged then." /><Select label="State" name="state_code" key={states.length + (org.state_code ?? '')} defaultValue={org.state_code ?? ''}><option value="">Choose</option>{states.map((s) => <option key={s.code} value={s.code}>{s.name}</option>)}</Select>
            <Input label="UPI ID" name="upi_id" defaultValue={org.upi_id ?? ''} placeholder="yourshop@okaxis" hint="Adds a UPI QR code to unpaid invoices" /></>}</div>
        <Area label="Address" name="address" defaultValue={org.address ?? ''} rows={3} />
        <footer><Button kind="primary" type="submit" busy={update.isPending}>Save</Button></footer>
      </Form></section>}
      {tab === 'process' && <Process org={org} busy={update.isPending} save={(settings) => update.mutate({ settings })} />}
      {tab === 'connect' && <div className="stack" style={{ maxWidth: 720 }}>
        <section className="card stack"><h2>Your enquiry page</h2><p>Share it on WhatsApp, Instagram or a printed QR. Every enquiry becomes a deal.</p><p className="note pre">{form}</p><div className="row"><a className="btn" href={form} target="_blank" rel="noreferrer">Open page</a><Button onClick={() => navigator.clipboard.writeText(form)}>Copy link</Button></div></section>
        <section className="card stack"><h2>Send leads from another website or app</h2><p className="pre muted">POST /api/public/hooks/leads with header X-API-Key and JSON: name, phone or email, message, source.</p><div><Button busy={key.isPending} onClick={() => key.mutate()}>Create a new API key</Button></div><small>A new key replaces the old one immediately.</small></section>
      </div>}
      {tab === 'team' && <div className="stack">{can('admin') && <div><Button kind="primary" onClick={() => setInviting(true)}>Invite someone</Button></div>}
        <Load q={team}>{(people) => <ul className="list">{people.map((p) => <li key={p.id}><div className="item"><span className="grow"><strong>{p.name}{p.id === user.id && ' (you)'}</strong><span>{p.phone ?? p.email}</span></span>{can('admin') && p.role !== 'owner' && p.id !== user.id ? <><select aria-label={`Role of ${p.name}`} style={{ width: 130 }} value={p.role} onChange={(e) => member.mutate({ id: p.id, role: e.target.value })}><option value="staff">Staff</option><option value="manager">Manager</option><option value="admin">Admin</option></select><Button onClick={() => reset.mutate(p.id)}>New password link</Button><Button onClick={() => member.mutate({ id: p.id, active: !p.active })}>{p.active ? 'Remove access' : 'Give access'}</Button></> : <Badge value={p.role} />}</div></li>)}</ul>}</Load></div>}
      {tab === 'account' && <section className="card" style={{ maxWidth: 480 }}><h2>Change password</h2><Form onSubmit={(v) => password.mutate(v)}><Input label="Current password" name="current" type="password" required autoComplete="current-password" /><Input label="New password" name="new" type="password" required minLength={10} autoComplete="new-password" hint="At least 10 characters" /><footer><Button kind="primary" type="submit" busy={password.isPending}>Change password</Button></footer></Form></section>}
      {inviting && <Modal title="Invite someone" onClose={() => setInviting(false)}><Form onSubmit={(v) => invite.mutate(v)}><Input label="Name" name="name" required minLength={2} /><Select label="Role" name="role" hint="Staff work with customers. Managers also manage documents and see AI metrics. Admins change settings."><option value="staff">Staff</option><option value="manager">Manager</option><option value="admin">Admin</option></Select><footer><Button kind="primary" type="submit" busy={invite.isPending}>Create link</Button></footer></Form></Modal>}
      {secret && <Modal title={secret.title} onClose={() => setSecret(null)}><p className="note pre">{secret.text}</p><p className="muted">You will not see this again.</p><footer><Button kind="primary" onClick={() => navigator.clipboard.writeText(secret.text)}>Copy</Button></footer></Modal>}
    </>
  )
}

function Process({ org, save, busy }: { org: Org; save: (s: Record<string, unknown>) => void; busy: boolean }) {
  const s = org.settings
  const fieldText = (f: DealField) => [f.label, f.type, f.options?.join(', ')].filter(Boolean).join(' | ')
  function submit(v: Record<string, string>) {
    const deal_fields = list(v.fields).map((line) => {
      const [label, type = 'text', options] = line.split('|').map((x) => x.trim())
      const old = s.deal_fields.find((f) => f.label === label)
      const kind = ['text', 'number', 'date', 'select'].includes(type) ? type : 'text'
      return { key: old?.key ?? `f_${label.toLowerCase().replace(/[^a-z0-9]+/g, '_').slice(0, 24)}_${Math.random().toString(36).slice(2, 6)}`, label, type: kind, options: kind === 'select' ? (options ?? '').split(',').map((o) => o.trim()).filter(Boolean) : null }
    })
    save({ stages: list(v.stages), ticket_categories: list(v.categories), deal_fields, follow_up_days: Number(v.follow), sla_hours: { urgent: Number(v.urgent), high: Number(v.high), normal: Number(v.normal), low: Number(v.low) }, autonomy: Object.fromEntries(AUTO.map(([k]) => [k, v[k] === 'on' ? 'auto' : 'ask'])) })
  }
  return <Form onSubmit={submit}>
    <section className="card form" style={{ maxWidth: 720 }}><h2>Sales</h2><div className="two"><Area label="Pipeline stages, one per line" name="stages" rows={6} required defaultValue={s.stages.join('\n')} /><Area label="Extra deal details, one per line" name="fields" rows={6} defaultValue={s.deal_fields.map(fieldText).join('\n')} hint="Name | text, number, date or select | choices" /></div><Input label="Suggest a follow-up after this many quiet days" name="follow" type="number" min={1} max={90} required defaultValue={s.follow_up_days} /></section>
    <section className="card form" style={{ maxWidth: 720 }}><h2>Support</h2><Area label="Ticket categories, one per line" name="categories" rows={5} required defaultValue={s.ticket_categories.join('\n')} /><fieldset style={{ border: 0, padding: 0 }}><legend style={{ fontWeight: 600, marginBottom: 6 }}>Reply within (hours)</legend><div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(110px, 1fr))', gap: 10 }}>{['urgent', 'high', 'normal', 'low'].map((p) => <Input key={p} label={p[0].toUpperCase() + p.slice(1)} name={p} type="number" min={1} max={720} required defaultValue={s.sla_hours[p]} />)}</div></fieldset></section>
    <section className="card form" style={{ maxWidth: 720 }}><h2>What agents may do without asking</h2>{AUTO.map(([k, label]) => <label key={k} className="check"><input type="checkbox" name={k} defaultChecked={s.autonomy[k] === 'auto'} /><span>{label}</span></label>)}<small>Messages, replies, quotes and documents always wait for a person.</small></section>
    <div><Button kind="primary" type="submit" busy={busy}>Save</Button></div>
  </Form>
}
