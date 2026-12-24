import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowUp, Loader2, Plus, Square, ThumbsDown, ThumbsUp } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import Markdown from 'react-markdown'
import { Link } from 'react-router-dom'
import remarkGfm from 'remark-gfm'
import { api, streamChat } from '../lib/api'
import { useSession } from '../lib/session'
import type { ChatMessage, Page } from '../lib/types'
import { Area, Button, Form, Modal, useAction } from '../ui'

const STEP: Record<string, string> = {
  search_knowledge: 'Searching your documents', find_contacts: 'Finding the customer', contact_history: 'Reading customer history', list_deals: 'Checking deals', find_products: 'Checking products',
  list_tickets: 'Checking tickets', read_ticket: 'Reading the ticket', business_numbers: 'Adding up the numbers', overdue_invoices: 'Checking overdue invoices', transfer_to_agent: 'Asking a specialist',
}
const IDEAS = ['Which deals need a follow-up this week?', 'किन ग्राहकों का भुगतान बाकी है?', 'What is our return policy?', 'Write an SOP for handling a customer complaint']
const LINKS: Record<string, string> = { publish_document: '/knowledge', create_task: '/', move_deal: '/deals' }

export const Md = ({ children }: { children: string }) => <div className="md"><Markdown remarkPlugins={[remarkGfm]} components={{ a: ({ href, children: c }) => <a href={href} target="_blank" rel="noreferrer nofollow">{c}</a>, img: () => null }}>{children}</Markdown></div>

function Teach({ message, onClose }: { message: ChatMessage; onClose: () => void }) {
  const { can } = useSession()
  const save = useAction((v: Record<string, string>) => api.post(`/messages/${message.id}/rate`, { rating: -1, correction: v.correction || null }), { done: 'Thank you. The assistant will use this next time.', then: onClose })
  return <Modal title="What should it have said?" onClose={onClose}>{can('manager') ? <Form onSubmit={(v) => save.mutate(v)}><Area label="Correct answer" name="correction" required rows={5} hint="Saved as a verified answer and preferred over other documents" /><footer><Button kind="primary" type="submit" busy={save.isPending}>Save answer</Button></footer></Form> : <p>Thanks for the feedback. A manager can add the correct answer under Documents.</p>}</Modal>
}

export function Assistant() {
  const { ai_enabled } = useSession()
  const client = useQueryClient()
  const [talk, setTalk] = useState<string | null>(null)
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [text, setText] = useState('')
  const [step, setStep] = useState<string | null>(null)
  const [problem, setProblem] = useState<string | null>(null)
  const [teach, setTeach] = useState<ChatMessage | null>(null)
  const running = useRef<AbortController | null>(null)
  const [busy, setBusy] = useState(false)
  const scroller = useRef<HTMLDivElement>(null)
  const stick = useRef(true)
  const talks = useQuery({ queryKey: ['conversations'], queryFn: () => api.get<Page<{ id: string; title: string }>>('/conversations') })

  useEffect(() => () => running.current?.abort(), [])
  useEffect(() => { if (stick.current) scroller.current?.scrollTo({ top: scroller.current.scrollHeight }) }, [messages, step, problem])

  const open = useCallback(async (id: string | null) => {
    running.current?.abort()
    setTalk(id); setProblem(null); setMessages([]); stick.current = true
    if (id) try { setMessages((await api.get<{ messages: ChatMessage[] }>(`/conversations/${id}`)).messages) } catch (e) { setProblem((e as Error).message) }
  }, [])

  async function ask(question: string) {
    question = question.trim()
    if (!question || busy) return
    const control = new AbortController()
    running.current = control
    const draft: ChatMessage = { id: 'draft', role: 'assistant', content: '', status: 'writing', citations: [], steps: [], rating: null }
    setMessages((m) => [...m, { ...draft, id: `u${Date.now()}`, role: 'user', content: question, status: 'complete' }, draft])
    setText(''); setProblem(null); setStep('Thinking'); setBusy(true); stick.current = true
    const change = (fn: (m: ChatMessage) => ChatMessage) => { if (running.current === control) setMessages((all) => all.map((m, i) => (i === all.length - 1 ? fn(m) : m))) }
    // Group small pieces per frame, so long answers stay smooth on low-cost phones.
    let pending = '', frame = 0
    const flush = () => { cancelAnimationFrame(frame); frame = 0; if (pending) { const add = pending; pending = ''; change((m) => ({ ...m, content: m.content + add })) } }
    try {
      await streamChat({ message: question, conversation_id: talk ?? undefined }, control.signal, (e) => {
        if (running.current !== control) return
        if (e.type === 'start') setTalk(e.conversation_id)
        else if (e.type === 'step') setStep(STEP[e.tool] ?? 'Preparing a draft for you')
        else if (e.type === 'delta') { setStep(null); pending += e.text; frame ||= requestAnimationFrame(flush) }
        else if (e.type === 'done') { flush(); change((m) => ({ ...m, id: e.message_id, status: 'complete', citations: e.citations, proposals: e.proposals })); void client.invalidateQueries({ predicate: (q) => q.queryKey[0] !== 'documents' }) }
        else { flush(); change((m) => ({ ...m, status: 'failed', proposals: e.proposals })); setProblem(e.message) }
      })
    } catch (e) {
      flush()
      change((m) => ({ ...m, status: 'stopped' }))
      if ((e as Error).name !== 'AbortError' && running.current === control) setProblem((e as Error).message)
    } finally {
      if (running.current === control) { setBusy(false); setStep(null) }
    }
  }
  const rate = useAction((m: ChatMessage) => api.post(`/messages/${m.id}/rate`, { rating: 1 }))
  const last = messages.findLast((m) => m.role === 'user')

  return (
    <div className="chat">
      <aside className="chat-list" aria-label="Past conversations"><Button icon={<Plus size={18} />} onClick={() => open(null)}>New chat</Button>{talks.data?.items.map((t) => <button type="button" className="talk" key={t.id} aria-current={t.id === talk} onClick={() => open(t.id)}>{t.title}</button>)}</aside>
      <section className="chat-main">
        <div className="chat-scroll" ref={scroller} onScroll={(e) => { const el = e.currentTarget; stick.current = el.scrollHeight - el.scrollTop - el.clientHeight < 80 }}>
          {!messages.length && !problem && <div className="stack"><div><h1>Ask about your business</h1><p className="muted">In English, हिन्दी, Hinglish or your own language.</p></div>{!ai_enabled && <p className="note warn">No AI model is connected yet, so answers show matching passages from your documents. See the setup guide.</p>}<div className="suggest">{IDEAS.map((i) => <Button key={i} onClick={() => ask(i)}>{i}</Button>)}</div></div>}
          <div className="thread" aria-live="off">
            {messages.map((m) => m.role === 'user' ? <div key={m.id} className="bubble mine pre">{m.content}</div> : (
              <div key={m.id} className="answer">
                {m.content && <Md>{m.content}</Md>}
                {m.status === 'stopped' && <small>Stopped before finishing.</small>}
                {m.citations.length > 0 && <div className="cites">{m.citations.map((c) => <Link key={c.n} to={`/knowledge/${c.document_id}`} title={c.snippet}>[{c.n}] {c.title}{c.page ? `, page ${c.page}` : ''}</Link>)}</div>}
                {m.proposals?.map((p) => <Link key={p.id} className="note" to={p.status === 'done' ? LINKS[p.action] ?? '/' : '/approvals'}>{p.status === 'done' ? 'Done' : 'Ready for approval'}: {p.title}</Link>)}
                {m.status === 'complete' && m.id !== 'draft' && <div className="row"><Button kind="ghost" aria-label="Good answer" aria-pressed={m.rating === 1} icon={<ThumbsUp size={16} fill={m.rating === 1 ? 'currentColor' : 'none'} />} onClick={() => { setMessages((all) => all.map((x) => (x.id === m.id ? { ...x, rating: 1 } : x))); rate.mutate(m) }} /><Button kind="ghost" aria-label="Wrong answer, correct it" icon={<ThumbsDown size={16} />} onClick={() => setTeach(m)} /></div>}
              </div>
            ))}
            {step && <div className="steps" role="status"><Loader2 size={16} className="spin" /> {step}</div>}
            {problem && <div className="note bad row spread" role="alert"><span>{problem}</span>{last && <Button onClick={() => ask(last.content)}>Try again</Button>}</div>}
          </div>
        </div>
        <form className="composer" onSubmit={(e) => { e.preventDefault(); void ask(text) }}>
          <textarea aria-label="Your question" rows={1} maxLength={8000} value={text} placeholder="Ask anything about your business" onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => { if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); void ask(text) } }} />
          {busy ? <Button icon={<Square size={16} fill="currentColor" />} aria-label="Stop" onClick={() => running.current?.abort()} /> : <Button kind="primary" type="submit" icon={<ArrowUp size={20} />} aria-label="Send" disabled={!text.trim()} />}
        </form>
      </section>
      {teach && <Teach message={teach} onClose={() => setTeach(null)} />}
    </div>
  )
}
