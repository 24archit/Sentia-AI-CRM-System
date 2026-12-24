import { App as Native } from '@capacitor/app'
import { Capacitor } from '@capacitor/core'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { BarChart3, BookOpen, CheckSquare, Handshake, Home as HomeIcon, IndianRupee, LifeBuoy, LogOut, MessageSquareText, MoreHorizontal, Package, Settings as Gear, Users } from 'lucide-react'
import { Suspense, lazy, useEffect, useState } from 'react'
import { NavLink, Navigate, Outlet, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { api, getSession, setSession } from './lib/api'
import { useSession, useSignedIn } from './lib/session'
import type { Approval, Page } from './lib/types'
import { Button, Empty, Modal, Skeleton } from './ui'

const page = <K extends string>(load: () => Promise<Record<K, React.ComponentType>>, name: K) => lazy(async () => ({ default: (await load())[name] }))
const Welcome = page(() => import('./pages/Welcome'), 'Welcome')
const Join = page(() => import('./pages/Welcome'), 'Join')
const Reset = page(() => import('./pages/Welcome'), 'Reset')
const Home = page(() => import('./pages/Home'), 'Home')
const Customers = page(() => import('./pages/Customers'), 'Customers')
const Customer = page(() => import('./pages/Customers'), 'Customer')
const Deals = page(() => import('./pages/Deals'), 'Deals')
const DealPage = page(() => import('./pages/Deals'), 'DealPage')
const Billing = page(() => import('./pages/Billing'), 'Billing')
const Bill = page(() => import('./pages/Billing'), 'Bill')
const BillEditor = page(() => import('./pages/Billing'), 'BillEditor')
const Products = page(() => import('./pages/Products'), 'Products')
const Support = page(() => import('./pages/Support'), 'Support')
const TicketPage = page(() => import('./pages/Support'), 'TicketPage')
const Knowledge = page(() => import('./pages/Knowledge'), 'Knowledge')
const DocumentPage = page(() => import('./pages/Knowledge'), 'DocumentPage')
const Assistant = page(() => import('./pages/Assistant'), 'Assistant')
const Approvals = page(() => import('./pages/Approvals'), 'Approvals')
const Insights = page(() => import('./pages/Insights'), 'Insights')
const Settings = page(() => import('./pages/Settings'), 'Settings')
const Enquiry = page(() => import('./pages/Public'), 'Enquiry')
const Track = page(() => import('./pages/Public'), 'Track')
const PublicBill = page(() => import('./pages/Public'), 'PublicBill')

const NAV = [
  ['/', 'Home', HomeIcon], ['/assistant', 'Assistant', MessageSquareText], ['/approvals', 'Approvals', CheckSquare], ['/deals', 'Deals', Handshake],
  ['/customers', 'Customers', Users], ['/billing', 'Billing', IndianRupee], ['/support', 'Support', LifeBuoy], ['/products', 'Products', Package],
  ['/knowledge', 'Documents', BookOpen], ['/insights', 'Insights', BarChart3], ['/settings', 'Settings', Gear],
] as const
const PHONE = ['/', '/deals', '/assistant', '/approvals']

function Frame() {
  const { org } = useSession()
  const [more, setMore] = useState(false)
  const { pathname } = useLocation()
  const client = useQueryClient()
  const pending = useQuery({ queryKey: ['approvals', 'pending'], queryFn: () => api.get<Page<Approval> & { pending: number }>('/approvals'), refetchInterval: 60_000 }).data?.pending ?? 0

  useEffect(() => { setMore(false); window.scrollTo(0, 0) }, [pathname])
  async function signOut() {
    const token = getSession()?.refresh_token
    if (token) await api.post('/auth/logout', { refresh_token: token }).catch(() => {})
    client.clear() // the next person on this device must not see cached customers
    setSession(null)
  }
  const link = ([to, label, Icon]: (typeof NAV)[number]) => (
    <NavLink key={to} to={to} end={to === '/'}>
      <Icon size={20} aria-hidden /> {label}
      {to === '/approvals' && pending > 0 && <span className="count" aria-label={`${pending} waiting`}>{pending}</span>}
    </NavLink>
  )
  return (
    <div className="app">
      <nav className="side" aria-label="Main">
        <div className="brand">Sentia<small>{org.name}</small></div>
        {NAV.map(link)}
        <span className="grow" />
        <Button kind="ghost" icon={<LogOut size={18} />} onClick={signOut}>Sign out</Button>
      </nav>
      <main><Suspense fallback={<Skeleton />}><Outlet /></Suspense></main>
      <nav className="bottom" aria-label="Main">
        {NAV.filter(([to]) => PHONE.includes(to)).sort((a, b) => PHONE.indexOf(a[0]) - PHONE.indexOf(b[0])).map(link)}
        <button type="button" onClick={() => setMore(true)}><MoreHorizontal size={20} aria-hidden /> More</button>
      </nav>
      {more && (
        <Modal title={org.name} onClose={() => setMore(false)}>
          <div className="more">{NAV.filter(([to]) => !PHONE.includes(to)).map(link)}<button type="button" onClick={signOut}><LogOut size={20} /> Sign out</button></div>
        </Modal>
      )}
    </div>
  )
}

function NativeBack() {
  const navigate = useNavigate()
  useEffect(() => {
    if (!Capacitor.isNativePlatform()) return
    const sub = Native.addListener('backButton', ({ canGoBack }) => (canGoBack ? navigate(-1) : void Native.exitApp()))
    return () => void sub.then((s) => s.remove())
  }, [navigate])
  return null
}

export default function App() {
  const signedIn = useSignedIn()
  return (
    <Suspense fallback={<div className="public"><Skeleton rows={3} /></div>}>
      <NativeBack />
      <Routes>
        <Route path="/f/:slug" element={<Enquiry />} />
        <Route path="/t/:token" element={<Track />} />
        <Route path="/i/:token" element={<PublicBill />} />
        <Route path="/join/:token" element={<Join />} />
        <Route path="/reset/:token" element={<Reset />} />
        {signedIn ? (
          <Route element={<Frame />}>
            <Route index element={<Home />} />
            <Route path="assistant" element={<Assistant />} />
            <Route path="approvals" element={<Approvals />} />
            <Route path="customers" element={<Customers />} />
            <Route path="customers/:id" element={<Customer />} />
            <Route path="deals" element={<Deals />} />
            <Route path="deals/:id" element={<DealPage />} />
            <Route path="billing" element={<Billing />} />
            <Route path="billing/new" element={<BillEditor />} />
            <Route path="billing/:id" element={<Bill />} />
            <Route path="billing/:id/edit" element={<BillEditor />} />
            <Route path="products" element={<Products />} />
            <Route path="support" element={<Support />} />
            <Route path="support/:id" element={<TicketPage />} />
            <Route path="knowledge" element={<Knowledge />} />
            <Route path="knowledge/:id" element={<DocumentPage />} />
            <Route path="insights" element={<Insights />} />
            <Route path="settings" element={<Settings />} />
            <Route path="login" element={<Navigate to="/" replace />} />
            <Route path="*" element={<Empty title="This page does not exist" />} />
          </Route>
        ) : (
          <Route path="*" element={<Welcome />} />
        )}
      </Routes>
    </Suspense>
  )
}
