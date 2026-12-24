import { useMutation, useQueryClient } from '@tanstack/react-query'
import { AlertCircle, CheckCircle2, Loader2, X } from 'lucide-react'
import { createContext, useCallback, useContext, useEffect, useId, useRef, useState } from 'react'
import type { ButtonHTMLAttributes, FormEvent, InputHTMLAttributes, ReactNode, SelectHTMLAttributes, TextareaHTMLAttributes } from 'react'

// --- Toasts
type Toast = { id: number; text: string; bad?: boolean }
const ToastContext = createContext<(text: string, bad?: boolean) => void>(() => {})
export const useToast = () => useContext(ToastContext)
export function Toasts({ children }: { children: ReactNode }) {
  const [items, setItems] = useState<Toast[]>([])
  const push = useCallback((text: string, bad?: boolean) => {
    const id = Date.now() + Math.random()
    setItems((x) => [...x.slice(-2), { id, text, bad }])
    setTimeout(() => setItems((x) => x.filter((t) => t.id !== id)), bad ? 7000 : 3500)
  }, [])
  return (
    <ToastContext value={push}>
      {children}
      <div className="toasts" role="status" aria-live="polite">
        {items.map((t) => (
          <div key={t.id} className={`toast ${t.bad ? 'bad' : ''}`}>
            {t.bad ? <AlertCircle size={18} /> : <CheckCircle2 size={18} />}
            <span>{t.text}</span>
          </div>
        ))}
      </div>
    </ToastContext>
  )
}

/** A write: shows errors, refreshes every list it could have changed. */
export function useAction<V = void, R = unknown>(fn: (v: V) => Promise<R>, opts: { done?: string; then?: (r: R) => void } = {}) {
  const toast = useToast()
  const client = useQueryClient()
  return useMutation({
    mutationFn: fn,
    onSuccess: (r) => {
      void client.invalidateQueries()
      if (opts.done) toast(opts.done)
      opts.then?.(r)
    },
    onError: (e) => toast(e.message, true),
  })
}

// --- Controls
interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> { kind?: 'primary' | 'plain' | 'ghost' | 'danger'; busy?: boolean; icon?: ReactNode }
export function Button({ kind = 'plain', busy, icon, children, className = '', disabled, ...rest }: ButtonProps) {
  return (
    <button type="button" className={`btn ${kind} ${children ? '' : 'square'} ${className}`} disabled={disabled || busy} aria-busy={busy} {...rest}>
      {busy ? <Loader2 size={18} className="spin" /> : icon}
      {children}
    </button>
  )
}

function Labelled({ label, hint, id, children }: { label: string; hint?: ReactNode; id: string; children: ReactNode }) {
  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      {children}
      {hint && <small>{hint}</small>}
    </div>
  )
}
type Common = { label: string; hint?: ReactNode }
export function Input({ label, hint, ...rest }: Common & InputHTMLAttributes<HTMLInputElement>) {
  const id = useId()
  return <Labelled {...{ label, hint, id }}><input id={id} {...rest} /></Labelled>
}
export function Area({ label, hint, ...rest }: Common & TextareaHTMLAttributes<HTMLTextAreaElement>) {
  const id = useId()
  return <Labelled {...{ label, hint, id }}><textarea id={id} rows={4} {...rest} /></Labelled>
}
export function Select({ label, hint, children, ...rest }: Common & SelectHTMLAttributes<HTMLSelectElement>) {
  const id = useId()
  return <Labelled {...{ label, hint, id }}><select id={id} {...rest}>{children}</select></Labelled>
}

/** Collects a form's named fields as trimmed strings. */
export function Form({ onSubmit, children, className = 'form' }: { onSubmit: (v: Record<string, string>) => void; children: ReactNode; className?: string }) {
  function submit(e: FormEvent<HTMLFormElement>) {
    e.preventDefault()
    const out: Record<string, string> = {}
    new FormData(e.currentTarget).forEach((v, k) => { if (typeof v === 'string') out[k] = v.trim() })
    onSubmit(out)
  }
  return <form className={className} onSubmit={submit}>{children}</form>
}

export function Modal({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const ref = useRef<HTMLDialogElement>(null)
  const id = useId()
  useEffect(() => {
    const d = ref.current!
    if (!d.open) d.showModal()
    return () => d.close()
  }, [])
  return (
    <dialog ref={ref} className={wide ? 'wide' : ''} aria-labelledby={id} onCancel={(e) => { e.preventDefault(); onClose() }}
      onMouseDown={(e) => { if (e.target === ref.current) onClose() }}>
      <div className="dialog-body">
        <header><h2 id={id}>{title}</h2><Button kind="ghost" icon={<X size={20} />} aria-label="Close" onClick={onClose} /></header>
        {children}
      </div>
    </dialog>
  )
}

const TONES: Record<string, string> = {
  won: 'good', paid: 'good', ready: 'good', resolved: 'good', accepted: 'good', done: 'good', positive: 'good', ok: 'good',
  open: 'info', issued: 'info', pending: 'warn', high: 'warn', queued: 'warn', processing: 'warn', executing: 'warn', stopped: 'warn',
  urgent: 'bad', lost: 'bad', failed: 'bad', overdue: 'bad', negative: 'bad', rejected: 'bad',
}
export const Badge = ({ value, label }: { value: string; label?: string }) => <span className={`badge ${TONES[value] ?? ''}`}>{label ?? value[0].toUpperCase() + value.slice(1)}</span>

export function Empty({ icon, title, children }: { icon?: ReactNode; title: string; children?: ReactNode }) {
  return <div className="empty">{icon}<strong>{title}</strong>{children}</div>
}
export const Skeleton = ({ rows = 5 }: { rows?: number }) => <div className="skeleton" role="status" aria-label="Loading">{Array.from({ length: rows }, (_, i) => <i key={i} />)}</div>

/** Every list and page has the same loading, error and retry behaviour. */
export function Load<T>({ q, children, rows }: { q: { data?: T; error: Error | null; refetch: () => unknown }; children: (data: T) => ReactNode; rows?: number }) {
  if (q.data !== undefined) return <>{children(q.data)}</>
  if (q.error) return <Empty icon={<AlertCircle size={28} />} title={q.error.message}><Button onClick={() => q.refetch()}>Try again</Button></Empty>
  return <Skeleton rows={rows} />
}

export function PageHead({ title, sub, children, back }: { title: ReactNode; sub?: ReactNode; children?: ReactNode; back?: ReactNode }) {
  return <div className="page-head"><div>{back}<h1>{title}</h1>{sub && <p>{sub}</p>}</div>{children && <div className="actions">{children}</div>}</div>
}
export function Tabs<T extends string>({ value, onChange, items }: { value: T; onChange: (v: T) => void; items: [T, string][] }) {
  return <div className="tabs" role="tablist">{items.map(([k, label]) => <button key={k} type="button" role="tab" aria-selected={value === k} onClick={() => onChange(k)}>{label}</button>)}</div>
}
export function useConfirm() {
  const [ask, setAsk] = useState<{ title: string; text: string; action: string; run: () => void } | null>(null)
  const node = ask && (
    <Modal title={ask.title} onClose={() => setAsk(null)}>
      <p>{ask.text}</p>
      <footer><Button onClick={() => setAsk(null)}>Go back</Button><Button kind="danger" onClick={() => { ask.run(); setAsk(null) }}>{ask.action}</Button></footer>
    </Modal>
  )
  return [node, setAsk] as const
}
export function useDebounced<T>(value: T, ms = 250) {
  const [v, set] = useState(value)
  useEffect(() => { const t = setTimeout(() => set(value), ms); return () => clearTimeout(t) }, [value, ms])
  return v
}
