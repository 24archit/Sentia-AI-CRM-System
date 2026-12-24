import '@fontsource-variable/hanken-grotesk'
import './styles.css'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import App from './App'
import { Crash } from './Crash'
import { ApiError } from './lib/api'
import { Toasts } from './ui'

const client = new QueryClient({
  defaultOptions: { queries: { staleTime: 15_000, retry: (n, e) => n < 2 && !(e instanceof ApiError && e.status >= 400 && e.status < 500) } },
})

// After an update, a page left open asks for files that are gone. Reload once to get the new version.
window.addEventListener('vite:preloadError', () => {
  const last = Number(sessionStorage.getItem('reloaded') ?? 0)
  if (Date.now() - last < 30_000) return
  sessionStorage.setItem('reloaded', String(Date.now()))
  location.reload()
})

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={client}>
      <Crash><BrowserRouter><Toasts><App /></Toasts></BrowserRouter></Crash>
    </QueryClientProvider>
  </StrictMode>,
)
