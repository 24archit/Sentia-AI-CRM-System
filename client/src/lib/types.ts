export type Role = 'staff' | 'manager' | 'admin' | 'owner'
export interface User { id: string; name: string; email: string | null; phone: string | null; role: Role; active: boolean }
export interface DealField { key: string; label: string; type: 'text' | 'number' | 'date' | 'select'; options?: string[] | null }
export interface OrgSettings {
  stages: string[]; deal_fields: DealField[]; ticket_categories: string[]; item_name: string
  sla_hours: Record<string, number>; follow_up_days: number; autonomy: Record<string, 'ask' | 'auto'>
}
export interface Org {
  id: string; name: string; slug: string; industry: string; country: string; currency: string; gstin: string | null
  state_code: string | null; address: string | null; phone: string | null; email: string | null; upi_id: string | null
  settings: OrgSettings; monthly_token_limit: number
}
export interface Session { access_token: string; refresh_token: string; user: User; org: Org; ai_enabled: boolean }
export interface Page<T> { items: T[]; next: string | null }
export interface Contact {
  id: string; name: string; company: string | null; phone: string | null; email: string | null; gstin: string | null
  state_code: string | null; address: string | null; source: string; tags: string[]; custom: Record<string, unknown>
  notes: string | null; consent_at: string | null; created_at: string
}
export interface Deal {
  id: string; title: string; contact_id: string; contact_name: string | null; stage: string; status: 'open' | 'won' | 'lost'
  value_minor: number; expected_close: string | null; lost_reason: string | null; custom: Record<string, string | number | null>
  owner_id: string | null; last_activity_at: string; score: number; reasons: { points: number; text: string }[]
}
export interface Activity {
  id: string; kind: string; title: string; body: string | null; contact_id: string | null; deal_id: string | null
  due_at: string | null; done_at: string | null; created_by: string; created_at: string; contact_name?: string | null
}
export interface Product {
  id: string; name: string; sku: string | null; description: string | null; kind: 'goods' | 'service'; hsn: string | null
  unit: string; price_minor: number; gst_rate: number; stock: number | null; active: boolean
}
export interface Line {
  product_id?: string | null; name: string; hsn: string | null; unit: string; qty: number; rate_minor: number
  discount_pct: number; gst_rate: number; taxable_minor?: number; tax_minor?: number; total_minor?: number
}
export interface Invoice {
  id: string; kind: 'quote' | 'invoice'; number: string | null; status: string; contact_id: string; contact_name: string | null
  deal_id: string | null; issue_date: string | null; due_date: string | null; place_of_supply: string | null; currency: string
  lines: Line[]; subtotal_minor: number; cgst_minor: number; sgst_minor: number; igst_minor: number; total_minor: number
  paid_minor: number; notes: string | null; share_token: string; created_at: string
}
export interface Ticket {
  id: string; number: number; subject: string; contact_id: string | null; contact_name: string | null; status: 'open' | 'pending' | 'resolved'
  priority: string; category: string | null; sentiment: string | null; language: string | null; summary: string | null
  channel: string; triage: string; due_at: string | null; created_at: string; track_token: string
}
export interface Message { id: string; author: 'customer' | 'team'; author_name: string | null; body: string; internal: boolean; ai_drafted: boolean; created_at: string }
export interface Approval {
  id: string; action: string; title: string; reason: string | null; payload: Record<string, any>; payload_hash: string; agent: string
  status: string; edited: boolean; automatic: boolean; result: Record<string, any> | null; created_at: string; decided_at: string | null
}
export interface Doc {
  id: string; title: string; source: 'upload' | 'url' | 'generated' | 'live' | 'answer'; source_url: string | null; filename: string | null
  status: 'draft' | 'queued' | 'processing' | 'ready' | 'failed'; error: string | null; visibility: 'internal' | 'customer'; version: number
  stats: Record<string, any>; sync_hours: number | null; synced_at: string | null; updated_at: string
}
export interface Citation { n: number; document_id: string; title: string; heading: string | null; page: number | null; snippet: string }
export interface Proposal { id: string; title: string; action: string; status: string }
export interface ChatMessage {
  id: string; role: 'user' | 'assistant'; content: string; status: string; citations: Citation[]
  steps: { tool: string; agent: string }[]; rating: number | null; proposals?: Proposal[]
}
export type ChatEvent =
  | { type: 'start'; conversation_id: string }
  | { type: 'step'; tool: string; agent: string }
  | { type: 'delta'; text: string }
  | { type: 'done'; message_id: string; citations: Citation[]; proposals: Proposal[] }
  | { type: 'error'; message: string; proposals?: Proposal[] }
export interface Metrics {
  business: {
    currency: string; pipeline: { stage: string; count: number; value: number }[]; open_value: number; new_contacts: number
    won: number; lost: number; won_value: number; win_rate: number | null; collected: number; outstanding: number
    overdue_count: number; overdue_value: number; tickets: number; open_tickets: number; first_reply_minutes: number | null; sla_met: number | null
  }
  collections: { day: string; value: number }[]
  ai: null | {
    runs: number; agents: { agent: string; runs: number; success_rate: number | null; p50_ms: number | null; p95_ms: number | null; first_token_ms: number | null; tokens: number; cost_usd: number }[]
    approved: number; rejected: number; approved_after_edit: number; acceptance_rate: number | null; helpful: number; not_helpful: number
    helpful_rate: number | null; document_coverage: number | null; tokens_this_month: number; token_limit: number
    last_eval: null | { hit_at_1: number; hit_at_5: number; mrr: number; cases: number; at: string }
  }
}
