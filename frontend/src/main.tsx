import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import './index.css'
import App from './App'
import { serviceWorkerUrl } from './lib/serviceWorker'

if ('serviceWorker' in navigator) {
  const register = () => {
    void navigator.serviceWorker.register(serviceWorkerUrl(import.meta.url), { scope: '/', updateViaCache: 'none' })
      .then(() => navigator.serviceWorker.ready)
      .then(registration => {
        const urls = performance.getEntriesByType('resource').map(entry => entry.name)
          .filter(value => { const url = new URL(value); return url.origin === location.origin && url.pathname.startsWith('/assets/') })
        registration.active?.postMessage({ type: 'CACHE_APP_SHELL', urls })
      }).catch(() => {})
  }
  if (document.readyState === 'complete') {
    register()
  } else {
    window.addEventListener('load', register)
  }
}

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <App />
  </StrictMode>,
)
