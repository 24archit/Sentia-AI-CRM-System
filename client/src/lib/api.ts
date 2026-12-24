import { Capacitor } from '@capacitor/core'
import type { ChatEvent, Session } from './types'

const BASE = (import.meta.env.VITE_API_BASE ?? '').replace(/\/$/, '')
if (Capacitor.isNativePlatform() && !BASE) console.error('Set VITE_API_BASE before building the app')
const STORE = 'sentia.session'

export class ApiError extends Error {
  status: number
  constructor(status: number, message: string) {
    super(message)
    this.status = status
  }
}

let session: Session | null = read()
const listeners = new Set<() => void>()

function read(): Session | null {
  try {
    return JSON.parse(localStorage.getItem(STORE) ?? 'null')
  } catch {
    return null
  }
}

export const getSession = () => session
export function setSession(next: Session | null) {
  session = next
  if (next) localStorage.setItem(STORE, JSON.stringify(next))
  else localStorage.removeItem(STORE)
  listeners.forEach((l) => l())
}
export function onSession(listener: () => void) {
  listeners.add(listener)
  return () => void listeners.delete(listener)
}
// Another tab may have rotated the token or signed out.
window.addEventListener('storage', (e) => {
  if (e.key === STORE) {
    session = read()
    listeners.forEach((l) => l())
  }
})

let refreshing: Promise<boolean> | null = null
function refresh(): Promise<boolean> {
  refreshing ??= (async () => {
    const token = session?.refresh_token
    if (!token) return false
    const r = await fetch(`${BASE}/api/auth/refresh`, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ refresh_token: token }),
    })
    if (r.ok) setSession(await r.json())
    else if (r.status === 401) setSession(null)
    return r.ok
  })().finally(() => (refreshing = null))
  return refreshing
}

function detail(data: unknown, status: number): string {
  const d = (data as { detail?: unknown } | null)?.detail
  if (typeof d === 'string') return d
  if (Array.isArray(d) && d[0]) {
    const field = String(d[0].loc?.at(-1) ?? '').replace(/_/g, ' ')
    return `${field ? field[0].toUpperCase() + field.slice(1) + ': ' : ''}${String(d[0].msg).replace('Value error, ', '')}`
  }
  return status >= 500 ? 'The server had a problem. Please try again.' : 'That did not work. Please try again.'
}

async function send(path: string, init: RequestInit, retry = true): Promise<Response> {
  const headers = new Headers(init.headers)
  if (session) headers.set('Authorization', `Bearer ${session.access_token}`)
  if (typeof init.body === 'string') headers.set('Content-Type', 'application/json')
  let r: Response
  try {
    r = await fetch(`${BASE}/api${path}`, { ...init, headers })
  } catch (e) {
    if ((e as Error).name === 'AbortError') throw e
    throw new ApiError(0, 'No connection. Check your internet and try again.')
  }
  if (r.status === 401 && retry && session && !path.startsWith('/auth/login') && (await refresh())) return send(path, init, false)
  if (!r.ok) throw new ApiError(r.status, detail(await r.json().catch(() => null), r.status))
  return r
}

async function call<T>(method: string, path: string, body?: unknown): Promise<T> {
  const payload = body === undefined ? undefined : body instanceof FormData ? body : JSON.stringify(body)
  const r = await send(path, { method, body: payload })
  return (r.status === 204 ? undefined : await r.json()) as T
}

export const api = {
  get: <T>(path: string) => call<T>('GET', path),
  post: <T = unknown>(path: string, body?: unknown) => call<T>('POST', path, body),
  put: <T = unknown>(path: string, body: unknown) => call<T>('PUT', path, body),
  patch: <T = unknown>(path: string, body: unknown) => call<T>('PATCH', path, body),
  del: (path: string) => call<void>('DELETE', path),
}

export async function download(path: string, filename: string) {
  const url = URL.createObjectURL(await (await send(path, {})).blob())
  const a = Object.assign(document.createElement('a'), { href: url, download: filename })
  a.click()
  setTimeout(() => URL.revokeObjectURL(url), 10_000)
}

/** Reads the answer as it is written. Lines can be split anywhere between network packets. */
export async function streamChat(body: { message: string; conversation_id?: string }, signal: AbortSignal, onEvent: (e: ChatEvent) => void) {
  const r = await send('/chat', { method: 'POST', body: JSON.stringify(body), signal })
  const reader = r.body!.pipeThrough(new TextDecoderStream()).getReader()
  let buffer = ''
  let finished = false
  for (;;) {
    const { done, value } = await reader.read()
    if (done) break
    buffer += value
    const parts = buffer.split('\n\n')
    buffer = parts.pop()!
    for (const part of parts) {
      if (!part.startsWith('data: ')) continue
      const event = JSON.parse(part.slice(6)) as ChatEvent
      if (event.type === 'done' || event.type === 'error') finished = true
      onEvent(event)
    }
  }
  if (!finished) throw new ApiError(0, 'The connection dropped before the answer finished.')
}
