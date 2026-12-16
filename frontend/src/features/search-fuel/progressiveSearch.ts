import { api, ApiError } from '../../shared/api'
import type { SmartResult, SmartSearchBody } from '../../shared/api'

type ActiveJob = { current: string | null }

function cancel(jobId: string) {
  // Navigation can interrupt this request. The server TTL bounds abandoned jobs.
  void api.cancelSearchJob(jobId).catch(() => {})
}

function waitForPoll(delay: number, signal: AbortSignal) {
  return new Promise<void>((resolve, reject) => {
    const timer = window.setTimeout(() => {
      signal.removeEventListener('abort', abort)
      resolve()
    }, delay)
    function abort() {
      window.clearTimeout(timer)
      reject(new DOMException('Aborted', 'AbortError'))
    }
    signal.addEventListener('abort', abort, { once: true })
  })
}

export async function progressiveSearch(
  body: SmartSearchBody,
  signal: AbortSignal,
  active: ActiveJob,
  onRevision: (result: SmartResult) => void,
): Promise<SmartResult> {
  const supersedes = active.current
  active.current = null
  const started = await api.startSearchJob(body, signal, supersedes).catch((error) => {
    if (supersedes) cancel(supersedes)
    throw error
  })
  // Some older adapters return the completed result directly.
  if ('snapshot' in started) return started as unknown as SmartResult
  const jobId = started.job_id
  if (signal.aborted) {
    cancel(jobId)
    throw new DOMException('Aborted', 'AbortError')
  }
  active.current = jobId
  let state = started
  let revision = 0
  let latest: SmartResult | null = null
  let delay = 500
  const deadline = Date.now() + 120000
  const fallback = async () => {
    signal.throwIfAborted()
    if (navigator.onLine === false) {
      if (latest) return latest
      throw new ApiError(0, 'network_unavailable')
    }
    // A lost job or incompatible server state gets one ordinary search, never another polling loop.
    try {
      return await api.search({ ...body, force_refresh: false }, signal)
    } catch (error) {
      if (latest && !signal.aborted) return latest
      throw error
    }
  }
  try {
    while (!signal.aborted) {
      if (state.job_id !== jobId) return fallback()
      if (state.status === 'failed') {
        active.current = null
        throw new ApiError(503, state.error ?? 'progressive_search_failed')
      }
      if (state.status === 'complete') {
        active.current = null
        return (state.revision >= revision && state.result) || latest || fallback()
      }
      if (state.status !== 'pending' && state.status !== 'partial') {
        active.current = null
        return fallback()
      }
      if (state.result && state.revision > revision) {
        revision = state.revision
        latest = state.result
        delay = 500
        onRevision(state.result)
      }
      if (Date.now() >= deadline) {
        if (latest) return latest
        throw new ApiError(504, 'search_timeout')
      }
      await waitForPoll(delay, signal)
      signal.throwIfAborted()
      try {
        state = await api.pollSearchJob(jobId, revision, signal)
      } catch (error) {
        signal.throwIfAborted()
        if (error instanceof ApiError && error.status === 404) {
          active.current = null
          return fallback()
        }
        if (latest) return latest
        throw error
      }
      if (state.revision <= revision) delay = Math.min(5000, delay * 2)
    }
    throw new DOMException('Aborted', 'AbortError')
  } finally {
    // A replacement start consumes the previous id synchronously before this finally runs.
    if (active.current === jobId) {
      active.current = null
      cancel(jobId)
    }
  }
}
