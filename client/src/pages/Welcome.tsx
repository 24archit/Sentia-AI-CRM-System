import { useQuery, useQueryClient } from '@tanstack/react-query'
import { useState } from 'react'
import { useNavigate, useParams } from 'react-router-dom'
import { api, setSession } from '../lib/api'
import type { Session } from '../lib/types'
import { Button, Form, Input, Select, useAction } from '../ui'

const COUNTRIES = [['IN', 'India', 'INR'], ['AE', 'United Arab Emirates', 'AED'], ['US', 'United States', 'USD'], ['GB', 'United Kingdom', 'GBP'], ['SG', 'Singapore', 'SGD'], ['AU', 'Australia', 'AUD'], ['CA', 'Canada', 'CAD'], ['DE', 'Germany', 'EUR']]
const Password = (p: { fresh?: boolean }) => <Input label="Password" name="password" type="password" required minLength={p.fresh ? 10 : 1} autoComplete={p.fresh ? 'new-password' : 'current-password'} hint={p.fresh ? 'At least 10 characters' : undefined} />

export function Welcome() {
  const [fresh, setFresh] = useState(false)
  const client = useQueryClient()
  const meta = useQuery({ queryKey: ['meta'], queryFn: () => api.get<{ industries: { key: string; label: string }[] }>('/meta'), staleTime: Infinity, enabled: fresh })
  const start = (s: Session) => { client.clear(); setSession(s) }
  const login = useAction((v: Record<string, string>) => api.post<Session>('/auth/login', v), { then: start })
  const signup = useAction((v: Record<string, string>) => api.post<Session>('/auth/signup', { ...v, currency: COUNTRIES.find((c) => c[0] === v.country)![2] }), { then: start })
  return (
    <div className="public"><div>
      <div><h1>Sentia</h1><p className="muted">{fresh ? 'Set up your business. It takes a minute.' : 'Sign in to your business'}</p></div>
      <div className="card">
        {fresh ? (
          <Form key="new" onSubmit={(v) => signup.mutate(v)}>
            <Input label="Business name" name="business_name" required minLength={2} autoComplete="organization" />
            <div className="two">
              <Select label="Type of business" name="industry" required defaultValue=""><option value="" disabled>Choose one</option>{meta.data?.industries.map((i) => <option key={i.key} value={i.key}>{i.label}</option>)}</Select>
              <Select label="Country" name="country" defaultValue="IN">{COUNTRIES.map(([k, n]) => <option key={k} value={k}>{n}</option>)}</Select>
            </div>
            <Input label="Your name" name="name" required minLength={2} autoComplete="name" />
            <Input label="Mobile number or email" name="login" required autoComplete="username" />
            <Password fresh />
            <Button kind="primary" type="submit" busy={signup.isPending}>Create business</Button>
          </Form>
        ) : (
          <Form key="in" onSubmit={(v) => login.mutate(v)}>
            <Input label="Mobile number or email" name="login" required autoComplete="username" />
            <Password />
            <Button kind="primary" type="submit" busy={login.isPending}>Sign in</Button>
          </Form>
        )}
      </div>
      {!fresh && <p className="muted">Forgot your password? Ask your admin for a new password link.</p>}
      <Button kind="ghost" onClick={() => setFresh(!fresh)}>{fresh ? 'I already have an account' : 'Set up a new business'}</Button>
    </div></div>
  )
}

export function Reset() {
  const { token } = useParams()
  const navigate = useNavigate()
  const client = useQueryClient()
  const save = useAction((v: Record<string, string>) => api.post<Session>('/auth/reset', { ...v, token }), { then: (s) => { client.clear(); setSession(s); navigate('/') } })
  return (
    <div className="public"><div>
      <h1>Choose a new password</h1>
      <div className="card"><Form onSubmit={(v) => save.mutate(v)}><Password fresh /><Button kind="primary" type="submit" busy={save.isPending}>Save and sign in</Button></Form></div>
    </div></div>
  )
}

export function Join() {
  const { token } = useParams()
  const navigate = useNavigate()
  const client = useQueryClient()
  const join = useAction((v: Record<string, string>) => api.post<Session>('/auth/accept-invite', { ...v, token }), { then: (s) => { client.clear(); setSession(s); navigate('/') } })
  return (
    <div className="public"><div>
      <div><h1>Join your team</h1><p className="muted">Choose how you will sign in.</p></div>
      <div className="card"><Form onSubmit={(v) => join.mutate(v)}>
        <Input label="Mobile number or email" name="login" required autoComplete="username" />
        <Password fresh />
        <Button kind="primary" type="submit" busy={join.isPending}>Join</Button>
      </Form></div>
    </div></div>
  )
}
