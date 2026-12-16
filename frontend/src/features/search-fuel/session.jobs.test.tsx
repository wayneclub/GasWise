import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import fixture from '../../test/fixtures/demo-search.json'
import { DEFAULT_PREFS } from '../../entities/profile/prefs'
import { useFuelSession } from './session'

const base = '/api/v1/smart/'
const pending = { job_id: 'job-12345678901234567890', status: 'pending', revision: 0 }
const initial = { override: { lat: 34, lng: -118 } }
const respond = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

beforeEach(() => { vi.useFakeTimers() })
afterEach(() => { vi.useRealTimers(); vi.restoreAllMocks() })

it('supersedes the current job in the next POST and ignores a late poll after abort', async () => {
  let release!: (value: Response) => void
  const fetch = vi.spyOn(globalThis, 'fetch')
    .mockResolvedValueOnce(respond(pending))
    .mockImplementationOnce(() => new Promise(resolve => { release = resolve }))
    .mockResolvedValueOnce(respond({ ...pending, job_id: 'job-22345678901234567890', status: 'complete', result: fixture }))
  const session = renderHook(() => useFuelSession(DEFAULT_PREFS))
  let old!: Promise<void>
  act(() => { old = session.result.current.start(initial) })
  await act(async () => vi.advanceTimersByTimeAsync(500))
  await act(async () => session.result.current.start({ override: { lat: 35, lng: -118 } }))
  expect(fetch.mock.calls[2][0]).toBe(base + 'search-jobs/start')
  expect(JSON.parse(String(fetch.mock.calls[2][1]?.body))).toMatchObject({ supersedes: pending.job_id })
  await act(async () => {
    release(respond({ ...pending, status: 'cancelled' }))
    await old
    await vi.advanceTimersByTimeAsync(5000)
  })
  expect(fetch).toHaveBeenCalledTimes(3)
  expect(session.result.current.result?.signature).toBe(fixture.signature)
  expect(sessionStorage.getItem('gaswise.fuel-session.v1')).not.toContain(pending.job_id)
})

it('cancels a pending job on unmount without polling or retrying a failed cancellation', async () => {
  const fetch = vi.spyOn(globalThis, 'fetch')
    .mockResolvedValueOnce(respond(pending))
    .mockResolvedValueOnce(respond({}, 404))
  const session = renderHook(() => useFuelSession(DEFAULT_PREFS))
  let old!: Promise<void>
  act(() => { old = session.result.current.start(initial) })
  await act(async () => {})
  session.unmount()
  await old
  await vi.advanceTimersByTimeAsync(5000)
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(fetch.mock.calls[1][0]).toBe(base + 'search-jobs/cancel')
  expect(JSON.parse(String(fetch.mock.calls[1][1]?.body))).toEqual({ job_id: pending.job_id })
})

it.each(['cancelled', 'future_state', 'missing'])('recovers once from a %s job without another polling loop', async status => {
  const fetch = vi.spyOn(globalThis, 'fetch')
    .mockResolvedValueOnce(respond(pending))
    .mockResolvedValueOnce(respond({ ...pending, status }, status === 'missing' ? 404 : 200))
    .mockResolvedValueOnce(respond(fixture))
  const session = renderHook(() => useFuelSession(DEFAULT_PREFS))
  let started!: Promise<void>
  act(() => { started = session.result.current.start(initial) })
  await act(async () => vi.advanceTimersByTimeAsync(500))
  await started
  await act(async () => vi.advanceTimersByTimeAsync(5000))
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([
    base + 'search-jobs/start', base + 'search-jobs/poll', base + 'search',
  ])
  expect(session.result.current.phase).toBe('ready')
})

it.each(['payment_unavailable', 'stale_quotes'])('refreshes the signed trip once after %s', async reason => {
  const reranked = { ...fixture, signature: 'a'.repeat(64), acquisition_needed: { reason } }
  const refreshed = { ...reranked, signature: 'b'.repeat(64) }
  const fetch = vi.spyOn(globalThis, 'fetch')
    .mockResolvedValueOnce(respond(fixture))
    .mockResolvedValueOnce(respond(reranked))
    .mockResolvedValueOnce(respond(refreshed))
  const session = renderHook(prefs => useFuelSession(prefs), { initialProps: DEFAULT_PREFS })
  await act(async () => session.result.current.start(initial))
  session.rerender({ ...DEFAULT_PREFS, payment: 'cash' })
  await act(async () => vi.advanceTimersByTimeAsync(250))
  await act(async () => vi.advanceTimersByTimeAsync(5000))
  expect(fetch.mock.calls.map(([url]) => url)).toEqual([
    base + 'search-jobs/start', base + 'rerank', base + 'refresh-prices',
  ])
  expect(JSON.parse(String(fetch.mock.calls[2][1]?.body))).toMatchObject({
    signature: reranked.signature, options: { payment_type: 'cash' },
  })
  expect(session.result.current.result?.signature).toBe(refreshed.signature)
})

it('preserves the displayed result when connectivity is lost during reranking', async () => {
  let release!: (value: Response) => void
  const online = vi.spyOn(navigator, 'onLine', 'get').mockReturnValue(true)
  const fetch = vi.spyOn(globalThis, 'fetch')
    .mockResolvedValueOnce(respond(fixture))
    .mockImplementationOnce(() => new Promise(resolve => { release = resolve }))
  const session = renderHook(prefs => useFuelSession(prefs), { initialProps: DEFAULT_PREFS })
  await act(async () => session.result.current.start(initial))
  session.rerender({ ...DEFAULT_PREFS, payment: 'cash' })
  await act(async () => vi.advanceTimersByTimeAsync(250))
  online.mockReturnValue(false)
  act(() => { window.dispatchEvent(new Event('offline')) })
  await act(async () => release(respond({ ...fixture, signature: 'd'.repeat(64), acquisition_needed: { reason: 'stale_quotes' } })))
  expect(fetch).toHaveBeenCalledTimes(2)
  expect(session.result.current.result?.signature).toBe(fixture.signature)
  expect(session.result.current.error?.code).toBe('network_unavailable')
  expect(session.result.current.reranking).toBe(false)
})

it('discards late results when transport cancellation is ineffective', async () => {
  vi.spyOn(AbortController.prototype, 'abort').mockImplementation(() => {})
  let release!: (value: Response) => void
  vi.spyOn(globalThis, 'fetch')
    .mockImplementationOnce(() => new Promise(resolve => { release = resolve }))
    .mockResolvedValueOnce(respond({ ...fixture, signature: 'new' }))
  const session = renderHook(() => useFuelSession(DEFAULT_PREFS))
  let first!: Promise<void>
  await act(async () => { first = session.result.current.start(initial) })
  await act(async () => session.result.current.start({ override: { lat: 35, lng: -118 } }))
  await act(async () => { release(respond({ ...fixture, signature: 'old' })); await first })
  expect(session.result.current.result?.signature).toBe('new')
})
