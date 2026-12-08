// Cache only the public app shell. Prices, signed snapshots, profiles and API responses stay out.
const SHELL_CACHE = 'gaswise-shell-v1'
const STATIC_PATHS = new Set(['/', '/index.html', '/favicon.svg', '/manifest.json'])
const publicAsset = url => url.origin === self.location.origin && (url.pathname.startsWith('/assets/') || STATIC_PATHS.has(url.pathname))

async function store(request, response) {
  if (response.ok) {
    const cache = await caches.open(SHELL_CACHE)
    await cache.put(request, response.clone())
    const entries = await cache.keys()
    const assets = entries.filter(entry => new URL(entry.url).pathname.startsWith('/assets/'))
    for (const entry of assets.slice(0, Math.max(0, assets.length - 96))) await cache.delete(entry)
  }
  return response
}

self.addEventListener('install', event => {
  event.waitUntil((async () => {
    const cache = await caches.open(SHELL_CACHE)
    await cache.addAll(['/favicon.svg'])
    await self.skipWaiting()
  })())
})
self.addEventListener('activate', event => event.waitUntil(self.clients.claim()))

self.addEventListener('message', event => {
  if (event.data?.type !== 'CACHE_APP_SHELL' || !Array.isArray(event.data.urls)) return
  // First-visit resources may finish before this worker takes control. Warm from the HTTP cache.
  event.waitUntil((async () => {
    await Promise.all(event.data.urls.slice(0, 64).filter(value => typeof value === 'string').map(async value => {
      const url = new URL(value, self.location.origin)
      if (!publicAsset(url)) return
      const request = new Request(url.href, { cache: 'force-cache' })
      await store(request, await fetch(request))
    }))
    // Promote HTML only after its bootstrap is available offline. A deployment during
    // warming must not replace a working shell with HTML for an uncached new bundle.
    const response = await fetch('/', { cache: 'no-cache' })
    const html = await response.clone().text()
    const scripts = [...html.matchAll(/src=["'](\/assets\/[^"']+\.js)["']/g)].map(match => match[1])
    const cache = await caches.open(SHELL_CACHE)
    if (scripts.length && (await Promise.all(scripts.map(path => cache.match(path)))).every(Boolean)) {
      await store(new Request(new URL('/', self.location.origin)), response)
    }
  })().catch(() => {}))
})

self.addEventListener('fetch', event => {
  if (event.request.method !== 'GET') return
  const url = new URL(event.request.url)
  if (!publicAsset(url)) return
  event.respondWith((async () => {
    const cacheRequest = event.request.mode === 'navigate' ? new Request(new URL('/', self.location.origin)) : event.request
    const cached = await caches.match(cacheRequest, { cacheName: SHELL_CACHE })
    if (event.request.mode === 'navigate') {
      if (cached && self.navigator.onLine === false) return cached
      const controller = new AbortController()
      const timer = setTimeout(() => controller.abort(), cached ? 1500 : 15000)
      try {
        const response = await fetch(event.request, { signal: controller.signal })
        if (!response.ok && cached) return cached
        // The loaded app promotes this HTML after warming its actual resources.
        return response
      } catch (error) {
        if (cached) return cached
        throw error
      } finally { clearTimeout(timer) }
    }
    if (cached) return cached
    return store(cacheRequest, await fetch(event.request))
  })())
})

self.addEventListener('push', event => {
  let data = {}
  try { data = event.data?.json() ?? {} } catch {}
  const title = typeof data.title === 'string' ? data.title : 'GasWise'
  const options = {
    body: typeof data.body === 'string' ? data.body : '',
    tag: typeof data.tag === 'string' ? data.tag : 'gaswise-smart-alert',
    data: { url: typeof data.url === 'string' && data.url.startsWith('/') ? data.url : '/' },
    icon: '/favicon.svg',
  }
  event.waitUntil(self.registration.showNotification(title, options))
})

self.addEventListener('notificationclick', event => {
  event.notification.close()
  const target = new URL(event.notification.data?.url || '/', self.location.origin).href
  event.waitUntil((async () => {
    const windows = await self.clients.matchAll({ type: 'window', includeUncontrolled: true })
    const existing = windows.find(client => new URL(client.url).origin === self.location.origin)
    if (existing) { await existing.navigate(target); return existing.focus() }
    return self.clients.openWindow(target)
  })())
})
