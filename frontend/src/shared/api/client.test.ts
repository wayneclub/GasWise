import { Blob as NodeBlob } from 'node:buffer'
import { gunzipSync } from 'node:zlib'
import { CompressionStream as NodeCompressionStream } from 'node:stream/web'
import { afterEach, expect, it, vi } from 'vitest'
import fixture from '../../test/fixtures/demo-search.json'

afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks(); vi.unstubAllGlobals() })

it('compresses large signed snapshots only after the gateway advertises support', async () => {
  vi.resetModules()
  vi.stubGlobal('Blob', NodeBlob)
  vi.stubGlobal('CompressionStream', NodeCompressionStream)
  const { api } = await import('./client')
  const fetch = vi.spyOn(globalThis, 'fetch').mockImplementation(async () => new Response('{}', { headers: { 'X-GasWise-Request-Encoding': 'gzip' } }))
  await api.resolveLocation('Los Angeles')
  const snapshot = structuredClone(fixture.snapshot)
  snapshot.warnings.push('A repeated source note. '.repeat(3000))
  await api.rerank(snapshot as any, fixture.signature, {})
  const init = fetch.mock.calls[1][1]!
  expect(init.headers).toMatchObject({ 'Content-Encoding': 'gzip' })
  const compressed = Buffer.from(init.body as ArrayBuffer)
  const body = gunzipSync(compressed).toString()
  expect(JSON.parse(body).snapshot).toEqual(snapshot)
  expect(compressed.length).toBeLessThan(Buffer.byteLength(body) / 3)
})

it('cancels a stalled request rather than waiting forever', async () => {
  vi.useFakeTimers()
  vi.resetModules()
  const { api } = await import('./client')
  vi.spyOn(globalThis, 'fetch').mockImplementation((_url, init) => new Promise((_resolve, reject) => {
    init?.signal?.addEventListener('abort', () => reject(new DOMException('Aborted', 'AbortError')))
  }))
  const pending = api.resolveLocation('Los Angeles').catch(error => error)
  await vi.advanceTimersByTimeAsync(66000)
  expect(await pending).toMatchObject({ status: 504, code: 'request_timeout' })
})
