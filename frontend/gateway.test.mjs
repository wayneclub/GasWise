import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { gzipSync } from 'node:zlib'
import { readdir, readFile } from 'node:fs/promises'
import { once } from 'node:events'
import { after, test } from 'node:test'

let calls = 0
const upstream = createServer(async (request, response) => {
  calls++
  assert.equal(request.headers.authorization, 'Bearer gateway-test-token')
  const chunks = []
  for await (const chunk of request) chunks.push(chunk)
  const body = JSON.parse(Buffer.concat(chunks).toString())
  response.setHeader('Content-Type', 'application/json')
  response.end(JSON.stringify({ echoed: body }))
})
upstream.listen(0, '127.0.0.1')
await once(upstream, 'listening')
process.env.PORT = '0'
process.env.GASWISE_API_URL = `http://127.0.0.1:${upstream.address().port}`
process.env.GASWISE_API_TOKEN = 'gateway-test-token'
const { server } = await import('./server.mjs')
if (!server.listening) await once(server, 'listening')
const base = `http://127.0.0.1:${server.address().port}`
after(async () => { await Promise.all([new Promise((resolve) => server.close(resolve)), new Promise((resolve) => upstream.close(resolve))]) })

test('serves the built app without service credentials', async () => {
  const result = await fetch(base)
  assert.equal(result.status, 200)
  assert.match(result.headers.get('content-type'), /text\/html/)
  assert.ok(!(await result.text()).includes('gateway-test-token'))
  const csp = result.headers.get('content-security-policy')
  assert.match(csp, /script-src 'self' https:\/\/static.cloudflareinsights.com https:\/\/www.googletagmanager.com;/)
  assert.match(csp, /connect-src 'self' https:\/\/cloudflareinsights.com https:\/\/www.googletagmanager.com https:\/\/\*.google-analytics.com https:\/\/\*.google.com;/)
  assert.doesNotMatch(csp, /unsafe-eval|script-src[^;]*unsafe-inline/)
  assert.equal(result.headers.get('cross-origin-opener-policy'), 'same-origin')
})
test('serves static root assets like analytics.js with long-lived cache headers', async () => {
  const result = await fetch(`${base}/analytics.js`)
  assert.equal(result.status, 200)
  assert.match(result.headers.get('cache-control'), /public, max-age=2592000/)
})
test('serves crawler files as cacheable text', async () => {
  for (const [path, type, content] of [
    ['/robots.txt', /^text\/plain/, /Sitemap: https:\/\/gaswise\.wayneclub\.com\/sitemap\.xml/],
    ['/sitemap.xml', /^application\/xml/, /<loc>https:\/\/gaswise\.wayneclub\.com\/<\/loc>/],
    ['/llms.txt', /^text\/plain/, /^# GasWise\n/],
  ]) {
    const result = await fetch(`${base}${path}`)
    assert.equal(result.status, 200, path)
    assert.match(result.headers.get('content-type'), type)
    assert.match(result.headers.get('cache-control'), /public, max-age=2592000/)
    assert.match(await result.text(), content)
  }
})
test('serves the social sharing image at the size the page declares', async () => {
  const html = await (await fetch(base)).text()
  const url = html.match(/property="og:image" content="([^"]+)"/)[1]
  const result = await fetch(`${base}${new URL(url).pathname}`)
  assert.equal(result.status, 200)
  assert.equal(result.headers.get('content-type'), 'image/png')
  assert.match(result.headers.get('cache-control'), /public, max-age=2592000/)
  const png = Buffer.from(await result.arrayBuffer())
  for (const [name, offset] of [['width', 16], ['height', 20]]) {
    assert.equal(png.readUInt32BE(offset), Number(html.match(new RegExp(`og:image:${name}" content="(\\d+)"`))[1]))
  }
})
test('serves the push service worker without browser or CDN caching', async () => {
  const result = await fetch(`${base}/sw.js`)
  assert.equal(result.status, 200)
  assert.equal(result.headers.get('cache-control'), 'no-store, max-age=0, must-revalidate')
  assert.equal(result.headers.get('cdn-cache-control'), 'no-store')
  assert.equal(result.headers.get('service-worker-allowed'), '/')
  assert.match(await result.text(), /notificationclick/)
})
test('injects server authentication and strips browser authorization', async () => {
  const result = await fetch(`${base}/api/v1/vehicles/resolve`, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: 'Bearer browser-value' }, body: JSON.stringify({ text: 'test car' }) })
  assert.equal(result.status, 200)
  assert.deepEqual(await result.json(), { echoed: { text: 'test car' } })
  assert.equal(result.headers.get('cache-control'), 'no-store')
})
test('proxies the bounded history reader with server authentication', async () => {
  const body = { source: 'waze', station_id: 'one', fuel_type: 'regular', days: 30 }
  const response = await fetch(`${base}/api/v1/prices/history`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
  assert.equal(response.status, 200)
  assert.deepEqual(await response.json(), { echoed: body })
})
test('rejects cross-origin credential use without upstream traffic', async () => {
  const previous = calls
  const result = await fetch(`${base}/api/v1/smart/search`, { method: 'POST', headers: { 'Content-Type': 'application/json', Origin: 'https://untrusted.example' }, body: '{}' })
  assert.equal(result.status, 403)
  assert.equal(calls, previous)
})
test('only proxies the supported app endpoints and JSON requests', async () => {
  assert.equal((await fetch(`${base}/api/v1/unknown`, { method: 'POST' })).status, 404)
  assert.equal((await fetch(`${base}/api/v1/smart/search`)).status, 405)
  assert.equal((await fetch(`${base}/api/v1/smart/search`, { method: 'POST', body: '{}' })).status, 415)
})
test('cannot read files outside the static build', async () => {
  const result = await fetch(`${base}/%2e%2e%2fbackend%2f.env`)
  assert.equal(result.status, 404)
  assert.equal((await result.json()).detail, 'not_found')
})
test('proxies explicit station search and comparison through the authenticated gateway', async () => {
  for (const path of ['/v1/smart/stations/search', '/v1/smart/stations/add', '/v1/smart/offline-pack']) {
    const body = { text: 'west covina costco gas station', signature: 'example' }
    const response = await fetch(`${base}/api${path}`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body) })
    assert.equal(response.status, 200)
    assert.deepEqual(await response.json(), { echoed: body })
  }
})

test('accepts compressed JSON snapshots and bounds decompression', async () => {
  const body = { text: 'station '.repeat(10000) }
  const response = await fetch(`${base}/api/v1/smart/rerank`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'Content-Encoding': 'gzip' }, body: gzipSync(JSON.stringify(body)) })
  assert.equal(response.status, 200)
  assert.equal(response.headers.get('X-GasWise-Request-Encoding'), 'gzip')
  assert.deepEqual(await response.json(), { echoed: body })
  const oversized = await fetch(`${base}/api/v1/smart/rerank`, { method: 'POST', headers: { 'Content-Type': 'application/json', 'Content-Encoding': 'gzip' }, body: gzipSync(JSON.stringify({ text: 'x'.repeat(2 * 1024 * 1024) })) })
  assert.equal(oversized.status, 413)
})

test('forwards progressive supersession and cancellation in POST bodies', async () => {
  for (const [action, body] of [['start', { supersedes: 'previous' }], ['cancel', { job_id: 'current' }]]) {
    const response = await fetch(`${base}/api/v1/smart/search-jobs/${action}`, {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
    })
    assert.equal(response.status, 200)
    assert.deepEqual(await response.json(), { echoed: body })
  }
})

test('enforces the gateway rate limit', async () => {
  let result
  for (let count = 0; count < 30; count++) result = await fetch(`${base}/api/v1/vehicles/resolve`, { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' })
  assert.equal(result.status, 429)
  assert.ok(Number(result.headers.get('retry-after')) > 0)
})


test('serves every CSS asset referenced by lazy-loaded production chunks', async () => {
  const dir = new URL('./dist/assets/', import.meta.url)
  const files = await readdir(dir)
  const referenced = new Set()
  for (const file of files.filter(name => name.endsWith('.js'))) {
    const source = await readFile(new URL(file, dir), 'utf8')
    for (const match of source.matchAll(/assets\/[^"'\s]+\.css/g)) referenced.add(match[0])
  }
  assert.ok(referenced.size > 0, 'production chunks must expose their CSS dependencies')
  for (const path of referenced) {
    const response = await fetch(`${base}/${path}`)
    assert.equal(response.status, 200, `missing lazy CSS dependency: ${path}`)
    assert.match(response.headers.get('content-type'), /text\/css/)
  }
})


test('compresses production JavaScript for bandwidth-limited connections', async () => {
  const assets = await readdir(new URL('./dist/assets/', import.meta.url))
  const script = assets.find(name => name.startsWith('vendor-react-') && name.endsWith('.js'))
  assert.ok(script)
  const response = await fetch(`${base}/assets/${script}`, { headers: { 'Accept-Encoding': 'gzip' } })
  assert.equal(response.status, 200)
  assert.equal(response.headers.get('content-encoding'), 'gzip')
  assert.match(response.headers.get('vary') ?? '', /Accept-Encoding/i)
})
