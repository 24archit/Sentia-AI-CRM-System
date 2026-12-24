import { getSession } from './api'

const locale = (currency: string) => (currency === 'INR' ? 'en-IN' : 'en')
export function money(minor: number, currency = getSession()?.org.currency ?? 'INR', short = false) {
  const value = minor / 100
  if (short && currency === 'INR' && Math.abs(value) >= 100_000) {
    const [n, unit] = Math.abs(value) >= 10_000_000 ? [value / 10_000_000, 'Cr'] : [value / 100_000, 'L']
    return `₹${n.toFixed(n >= 100 ? 0 : 2).replace(/\.?0+$/, '')} ${unit}`
  }
  return new Intl.NumberFormat(locale(currency), { style: 'currency', currency, minimumFractionDigits: minor % 100 ? 2 : 0, maximumFractionDigits: 2 }).format(value)
}
/** Rupees typed by a person to paise, without floating point drift. */
export const toMinor = (text: string) => Math.round(Number(text.replace(/,/g, '') || 0) * 100)
export const percent = (v: number | null | undefined) => (v == null ? 'No data' : `${Math.round(v * 100)}%`)
export const day = (iso: string | null) => (iso ? new Date(iso.length === 10 ? iso + 'T00:00' : iso).toLocaleDateString('en-IN', { day: 'numeric', month: 'short', year: 'numeric' }) : '')
export const time = (iso: string) => new Date(iso).toLocaleString('en-IN', { day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' })
export function ago(iso: string) {
  const s = (Date.now() - new Date(iso).getTime()) / 1000
  const rtf = new Intl.RelativeTimeFormat('en', { numeric: 'auto' })
  for (const [unit, size] of [['day', 86400], ['hour', 3600], ['minute', 60]] as const) if (Math.abs(s) >= size) return rtf.format(-Math.trunc(s / size), unit)
  return 'just now'
}
export const localDate = (d = new Date()) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
export const whatsapp = (phone: string, text = '') => `https://wa.me/${phone.replace(/\D/g, '')}${text ? `?text=${encodeURIComponent(text)}` : ''}`
/** Links we hand to customers must work outside the app. */
export const shareUrl = (path: string) => `${(import.meta.env.VITE_PUBLIC_URL || window.location.origin).replace(/\/$/, '')}${path}`
