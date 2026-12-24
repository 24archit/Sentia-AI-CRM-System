import { useQuery } from '@tanstack/react-query'
import { BookOpen, ChevronLeft, FilePlus2, Globe, Search, Upload } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useParams } from 'react-router-dom'
import { api, download } from '../lib/api'
import { ago, percent } from '../lib/format'
import { useSession } from '../lib/session'
import type { Citation, Doc } from '../lib/types'
import { Area, Badge, Button, Empty, Form, Input, Load, Modal, PageHead, Select, Tabs, useAction, useConfirm, useDebounced, useToast } from '../ui'
import { Md } from './Assistant'

interface List { items: Doc[]; kinds: { key: string; label: string }[]; formats: string[]; max_mb: number }
const SOURCE: Record<Doc['source'], string> = { upload: 'Uploaded file', url: 'Website', generated: 'Written here', live: 'Updates from your products', answer: 'Verified answer' }
const waiting = (d: Doc) => d.status === 'queued' || d.status === 'processing'
const Status = ({ d }: { d: Doc }) => <Badge value={d.status} label={{ queued: 'In queue', processing: d.version || d.source !== 'generated' ? 'Reading' : 'Writing', ready: 'Ready', draft: 'Draft', failed: 'Failed' }[d.status]} />
const WhoSees = () => <Select label="Who can this be quoted to?" name="visibility" hint="Replies to customers only use documents marked for customers"><option value="internal">Only my team</option><option value="customer">Customers too</option></Select>

export function Knowledge() {
  const { can, org } = useSession()
  const navigate = useNavigate()
  const [tab, setTab] = useState<'docs' | 'gaps' | 'tests'>('docs')
  const [open, setOpen] = useState<'upload' | 'url' | 'write' | null>(null)
  const [q, setQ] = useState('')
  const [files, setFiles] = useState<File[]>([])
  const term = useDebounced(q, 400)
  const toast = useToast()
  const list = useQuery({ queryKey: ['documents'], queryFn: () => api.get<List>('/documents'), refetchInterval: (x) => (x.state.data?.items.some(waiting) ? 2500 : false) })
  const found = useQuery({ queryKey: ['search', term], enabled: term.length > 2, queryFn: () => api.get<{ results: (Citation & { score: number; verified: boolean })[]; weak: boolean }>(`/search?q=${encodeURIComponent(term)}`) })
  const upload = useAction(async (v: Record<string, string>) => {
    let failed = 0
    for (const f of files) {
      const d = new FormData()
      d.append('file', f); d.append('visibility', v.visibility)
      await api.post('/documents/upload', d).catch((e) => { failed++; toast(`${f.name}: ${e.message}`, true) })
    }
    if (failed === files.length) throw new Error('Nothing was uploaded')
  }, { done: 'Uploaded. Reading the documents now.', then: () => { setOpen(null); setFiles([]) } })
  const site = useAction((v: Record<string, string>) => api.post('/documents/url', { ...v, sync_hours: v.sync_hours ? Number(v.sync_hours) : null }), { done: 'Website added', then: () => setOpen(null) })
  const write = useAction((v: Record<string, string>) => api.post<Doc>('/documents/generate', v), { then: (d) => navigate(`/knowledge/${d.id}`) })
  return (
    <>
      <PageHead title="Documents" sub="What the assistant knows about your business.">
        {can('manager') && <><Button icon={<Upload size={18} />} onClick={() => setOpen('upload')}>Upload</Button><Button icon={<Globe size={18} />} onClick={() => setOpen('url')}>Add website</Button></>}
        <Button kind="primary" icon={<FilePlus2 size={18} />} onClick={() => setOpen('write')}>Write a document</Button>
      </PageHead>
      <Tabs value={tab} onChange={setTab} items={[['docs', 'Documents'], ['gaps', 'Unanswered questions'], ['tests', 'Accuracy tests']]} />
      {tab === 'docs' && <>
        <div className="search" style={{ marginBottom: 14 }}><Search size={18} /><input aria-label="Search inside documents" placeholder="Search inside documents, in any language" value={q} onChange={(e) => setQ(e.target.value)} /></div>
        {term.length > 2 ? <Load q={found}>{(d) => <div className="stack">{d.weak && <p className="note warn">Your documents do not clearly cover this. These are the closest passages.</p>}{d.results.length ? <ul className="list">{d.results.map((r) => <li key={r.n}><Link className="item" to={`/knowledge/${r.document_id}`}><span className="grow"><strong>{r.title}{r.page ? `, page ${r.page}` : ''}</strong><span style={{ whiteSpace: 'normal' }}>{r.snippet}</span></span>{r.verified && <Badge value="done" label="Verified" />}</Link></li>)}</ul> : <Empty title="Nothing found" />}</div>}</Load>
          : <Load q={list}>{(d) => d.items.length ? <ul className="list">{d.items.map((x) => <li key={x.id}><Link className="item" to={`/knowledge/${x.id}`}><span className="grow"><strong>{x.title}</strong><span>{x.error ?? [SOURCE[x.source], x.visibility === 'customer' ? 'customers too' : 'only my team', `updated ${ago(x.updated_at)}`].join(' · ')}</span></span><Status d={x} /></Link></li>)}</ul> : <Empty icon={<BookOpen size={28} />} title="No documents yet"><p>Upload price lists, policies, brochures, spreadsheets, scans or photos.</p></Empty>}</Load>}
      </>}
      {tab === 'gaps' && <Gaps />}
      {tab === 'tests' && <Tests docs={list.data?.items ?? []} />}
      {open === 'upload' && <Modal title="Upload documents" onClose={() => setOpen(null)}><Form onSubmit={(v) => upload.mutate(v)}><Input label="Files" type="file" multiple required accept={list.data?.formats.map((f) => `.${f}`).join(',')} onChange={(e) => setFiles([...(e.target.files ?? [])])} hint={`PDF, Word, Excel, PowerPoint, CSV, email, scans and photos, up to ${list.data?.max_mb ?? 25} MB each`} /><WhoSees /><footer><Button kind="primary" type="submit" busy={upload.isPending}>Upload</Button></footer></Form></Modal>}
      {open === 'url' && <Modal title="Add a website page" onClose={() => setOpen(null)}><Form onSubmit={(v) => site.mutate(v)}><Input label="Page address" name="url" type="url" required placeholder="https://" /><Input label="Name" name="title" /><Select label="Check for changes" name="sync_hours" defaultValue="24"><option value="6">Every 6 hours</option><option value="24">Every day</option><option value="168">Every week</option><option value="">Never</option></Select><WhoSees /><footer><Button kind="primary" type="submit" busy={site.isPending}>Add page</Button></footer></Form></Modal>}
      {open === 'write' && <Modal title="Write a document" onClose={() => setOpen(null)}><Form onSubmit={(v) => write.mutate(v)}><Select label="Type" name="kind">{list.data?.kinds.map((k) => <option key={k.key} value={k.key}>{k.label}</option>)}</Select><Input label="Title" name="title" required minLength={2} placeholder={`${org.name} return policy`} /><Area label="What should it say?" name="instructions" rows={5} placeholder="Returns within 7 days with bill. No returns on sale items." /><footer><Button kind="primary" type="submit" busy={write.isPending || !list.data}>Write draft</Button></footer></Form></Modal>}
    </>
  )
}

function AnswerForm({ question, onClose }: { question: string; onClose: () => void }) {
  const save = useAction((v: Record<string, string>) => api.post('/knowledge/answers', v), { done: 'Answer saved and added to accuracy tests', then: onClose })
  return <Modal title="Add the answer" onClose={onClose}><Form onSubmit={(v) => save.mutate(v)}><Input label="Question" name="question" required defaultValue={question} /><Area label="Answer" name="answer" required rows={5} /><WhoSees /><footer><Button kind="primary" type="submit" busy={save.isPending}>Save answer</Button></footer></Form></Modal>
}
function Gaps() {
  const { can } = useSession()
  const [answer, setAnswer] = useState<string | null>(null)
  const q = useQuery({ queryKey: ['gaps'], queryFn: () => api.get<{ items: { id: string; question: string; count: number }[] }>('/knowledge/gaps') })
  const dismiss = useAction((id: string) => api.post(`/knowledge/gaps/${id}/dismiss`))
  return <><p className="muted" style={{ marginBottom: 12 }}>Questions your documents did not cover. Answer one and the assistant knows it from then on.</p>
    <Load q={q}>{(d) => d.items.length ? <ul className="list">{d.items.map((g) => <li key={g.id}><div className="item"><span className="grow"><strong>{g.question}</strong><span>Asked {g.count === 1 ? 'once' : `${g.count} times`}</span></span>{can('manager') && <><Button kind="ghost" onClick={() => dismiss.mutate(g.id)}>Dismiss</Button><Button onClick={() => setAnswer(g.question)}>Answer</Button></>}</div></li>)}</ul> : <Empty title="No unanswered questions" />}</Load>
    {answer && <AnswerForm question={answer} onClose={() => setAnswer(null)} />}</>
}
function Tests({ docs }: { docs: Doc[] }) {
  const { can } = useSession()
  const [adding, setAdding] = useState(false)
  const q = useQuery({ queryKey: ['evals'], queryFn: () => api.get<{ cases: { id: string; question: string; document: string | null; must_contain: string | null }[]; runs: { id: string; at: string; cases: number; hit_at_1: number; hit_at_5: number; results: { question: string; rank: number | null; found: string | null; expected: string }[] }[] }>('/evals') })
  const run = useAction(() => api.post('/evals/run'), { done: 'Test finished' })
  const add = useAction((v: Record<string, string>) => api.post('/evals/cases', { ...v, document_id: v.document_id || null }), { done: 'Test question added', then: () => setAdding(false) })
  const remove = useAction((id: string) => api.del(`/evals/cases/${id}`))
  return <Load q={q}>{(d) => { const last = d.runs[0]; const missed = last?.results.filter((r) => r.rank !== 1) ?? []; return <div className="stack">
    <div className="row spread"><p className="muted grow">Real questions with a known source. Run them after changing documents to check answers still come from the right place.</p>{can('manager') && <div className="row"><Button onClick={() => setAdding(true)}>Add question</Button><Button kind="primary" disabled={!d.cases.length} busy={run.isPending} onClick={() => run.mutate()}>Run test</Button></div>}</div>
    {last && <div className="stats"><div className="stat"><span>Right source first</span><strong>{percent(last.hit_at_1)}</strong></div><div className="stat"><span>In top five</span><strong>{percent(last.hit_at_5)}</strong></div><div className="stat"><span>Questions tested</span><strong>{last.cases}</strong></div></div>}
    {missed.length > 0 && <section className="card"><h2>Needs attention</h2><ul className="list">{missed.map((r) => <li key={r.question}><div className="item"><span className="grow"><strong>{r.question}</strong><span>Expected {r.expected}, found {r.found ?? 'nothing'}</span></span></div></li>)}</ul></section>}
    {d.cases.length ? <ul className="list">{d.cases.map((c) => <li key={c.id}><div className="item"><span className="grow"><strong>{c.question}</strong><span>{c.document ?? `Contains "${c.must_contain}"`}</span></span>{can('manager') && <Button kind="ghost" onClick={() => remove.mutate(c.id)}>Remove</Button>}</div></li>)}</ul> : <Empty title="No test questions yet" />}
    {adding && <Modal title="Add a test question" onClose={() => setAdding(false)}><Form onSubmit={(v) => add.mutate(v)}><Input label="Question" name="question" required minLength={3} /><Select label="Which document has the answer?" name="document_id"><option value="">Any document</option>{docs.filter((x) => x.version).map((x) => <option key={x.id} value={x.id}>{x.title}</option>)}</Select><Input label="Text the passage must contain" name="must_contain" hint="For example: 7 days" /><footer><Button kind="primary" type="submit" busy={add.isPending}>Add</Button></footer></Form></Modal>}
  </div> }}</Load>
}

export function DocumentPage() {
  const { id } = useParams()
  const { can } = useSession()
  const navigate = useNavigate()
  const toast = useToast()
  const file = useRef<HTMLInputElement>(null)
  const [edit, setEdit] = useState<string | null>(null)
  const [confirm, ask] = useConfirm()
  const q = useQuery({ queryKey: ['document', id], queryFn: () => api.get<{ document: Doc; content: string; chunks: { kind: string; heading: string | null; page: number | null; text: string }[] }>(`/documents/${id}`), refetchInterval: (x) => (x.state.data && waiting(x.state.data.document) ? 2000 : false) })
  const doc = q.data?.document
  useEffect(() => { if (doc?.status === 'draft' && q.data && edit === null) setEdit(q.data.content) }, [doc?.status, q.data, edit])
  const patch = useAction((v: Record<string, unknown>) => api.patch(`/documents/${id}`, v), { done: 'Saved' })
  const publish = useAction(async () => { if (edit !== null) await api.patch(`/documents/${id}`, { content: edit }); return api.post(`/documents/${id}/publish`) }, { done: 'Reading it now. It will be searchable in a moment.', then: () => setEdit(null) })
  const replace = useAction((f: File) => { const d = new FormData(); d.append('file', f); return api.put(`/documents/${id}/file`, d) }, { done: 'New version uploaded' })
  const remove = useAction(() => api.del(`/documents/${id}`), { done: 'Document deleted', then: () => navigate('/knowledge') })
  const save = (path: string, name: string) => download(path, name).catch((e) => toast(e.message, true))
  return (
    <Load q={q}>{({ document: d, content, chunks }) => (
      <>
        <PageHead back={<Link className="back" to="/knowledge"><ChevronLeft size={16} /> Documents</Link>} title={d.title} sub={<>{SOURCE[d.source]} <Status d={d} /></>}>
          {d.source === 'upload' ? <Button onClick={() => save(`/documents/${id}/download?format=original`, d.filename!)}>Download</Button> : content && <Button onClick={() => save(`/documents/${id}/download`, `${d.title}.docx`)}>Download Word</Button>}
          {can('manager') && <>{d.source === 'upload' && <Button busy={replace.isPending} onClick={() => file.current?.click()}>Upload new version</Button>}
            {d.status === 'draft' || edit !== null ? <Button kind="primary" busy={publish.isPending} onClick={() => publish.mutate()}>Publish</Button> : (d.source === 'url' || d.status === 'failed') && !waiting(d) && <Button onClick={() => publish.mutate()}>Refresh now</Button>}</>}
        </PageHead>
        <input ref={file} hidden type="file" onChange={(e) => { const f = e.target.files?.[0]; if (f) replace.mutate(f); e.target.value = '' }} />
        {d.error && <p className={`note ${d.status === 'failed' ? 'bad' : 'warn'}`} style={{ marginBottom: 14 }}>{d.error}</p>}
        <div className="grid2">
          <section className="card stack">
            {waiting(d) && !content ? <p role="status">{d.source === 'generated' ? 'Writing your draft. This can take a minute.' : 'Reading the document. Scans take longer.'}</p>
              : edit !== null ? <><Area label="Document (Markdown)" rows={24} value={edit} onChange={(e) => setEdit(e.target.value)} /><div className="row"><Button busy={patch.isPending} onClick={() => patch.mutate({ content: edit }, { onSuccess: () => d.status !== 'draft' && setEdit(null) })}>Save</Button></div></>
                : <>{['generated', 'answer'].includes(d.source) && can('manager') && <div><Button onClick={() => setEdit(content)}>Edit</Button></div>}<Md>{content.slice(0, 60_000)}</Md></>}
          </section>
          <div className="stack">
            {can('manager') && <section className="card stack">
              <Select label="Who can this be quoted to?" value={d.visibility} onChange={(e) => patch.mutate({ visibility: e.target.value })}><option value="internal">Only my team</option><option value="customer">Customers too</option></Select>
              {d.source === 'url' && <><a href={d.source_url!} target="_blank" rel="noreferrer">Open the page</a><Select label="Check for changes" value={d.sync_hours ?? ''} onChange={(e) => patch.mutate({ sync_hours: e.target.value ? Number(e.target.value) : null })}><option value="6">Every 6 hours</option><option value="24">Every day</option><option value="168">Every week</option><option value="">Never</option></Select>{d.synced_at && <small>Last checked {ago(d.synced_at)}</small>}</>}
              {d.source !== 'live' && <Button kind="ghost" onClick={() => ask({ title: 'Delete this document?', text: 'The assistant will stop using it. This cannot be undone.', action: 'Delete', run: () => remove.mutate() })}>Delete</Button>}
            </section>}
            {d.version > 0 && <section className="card stack"><h2>How it was read</h2><p>{d.stats.chunks} passages{d.stats.tables ? `, ${d.stats.tables} with tables` : ''}{d.stats.pages ? `, ${d.stats.pages} pages` : ''}{d.stats.ocr ? ', includes scanned text' : ''}.</p><small>Version {d.version}. Last update re-read {d.stats.embedded} passages and kept {d.stats.reused}.</small>
              <details><summary>Show passages</summary><div className="stack" style={{ marginTop: 12 }}>{chunks.map((c, n) => <div key={n}><small>{c.heading}{c.page ? `, page ${c.page}` : ''}</small><div>{c.kind === 'table' ? <Md>{c.text}</Md> : <p className="pre">{c.text}</p>}</div></div>)}</div></details></section>}
          </div>
        </div>
        {confirm}
      </>
    )}</Load>
  )
}
