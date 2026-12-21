import { constrainedConnection } from '../../shared/browser'
import { progressiveSearch } from './progressiveSearch'
import { useCallback, useEffect, useRef, useState } from 'react'
import { ApiError, api } from '../../shared/api'
import type { RankOptions, SmartResult, SmartSearchBody } from '../../shared/api'
import { effectiveFuel, type Prefs } from '../../entities/profile'
import { clearFuelSession, loadFuelSession, saveFuelSession } from '../../entities/profile'

import type { Origin } from '../../shared/browser'
export type { Origin } from '../../shared/browser'

export type Phase = 'idle' | 'locating' | 'searching' | 'ready' | 'error'

export interface SessionError {
  kind: 'location' | 'api'
  code: string
  retryAfterSeconds?: number | null
  at: number
}

function rankOptions(prefs: Prefs): Partial<RankOptions> {
  return {
    strategy: prefs.preference === 'money' ? 'cheapest_overall' : prefs.preference === 'time' ? 'fastest_stop' : 'best_value',
    gallons: String(prefs.gallons),
    ...(!prefs.vehicle && prefs.mpg ? { mpg: String(prefs.mpg) } : {}),
    payment_type: prefs.payment,
    credit_cashback_percent: prefs.creditCashbackPercent || '0',
    memberships: prefs.costco ? ['costco'] : [],
    time_value_per_hour: String(prefs.timeValuePerHour ?? 15),
    allow_unknown_payment: prefs.allowUnknownPayment,
    unknown_payment_credit_markup: '0.20',
    prefer_top_tier: prefs.preferTopTier,
    excluded_brands: prefs.excludedBrands,
    preferred_brands: prefs.preferredBrands,
    excluded_stations: prefs.excludedStations,
    opening_policy: 'require_open',
    max_results: 100,
  }
}

export function searchBody(prefs: Prefs, origin: Origin): SmartSearchBody {
  return {
    ...rankOptions(prefs),
    origin,
    radius_meters: (prefs.searchRadiusMiles ?? 5) * 1609.344,
    max_results: 100,
    calculate_routes: true,
    // Fast First Render: route_limit 0 gives instant (<1s) straight-line road-factor estimate;
    // the background task then enriches top candidates with real Google Maps routes asynchronously.
    route_limit: 0,
    estimate_unrouted_routes: true,
    discovery_tiles: 8,
    // Keep a cold search to one GasBuddy page so pagination does not delay the
    // first result. Shared cache and background collection can still add coverage.
    gasbuddy_page_limit: 1,
    station_lookup_limit: 5,
    maps_detail_limit: 5,
    trip_mode: prefs.tripMode,
    ...(prefs.tripMode === 'on_route' && prefs.destination ? { destination: prefs.destination, discover_along_route: true } : {}),
    ...(prefs.vehicle
      ? { vehicle_id: prefs.vehicle.id }
      : { fuel_type: effectiveFuel(prefs), mpg: prefs.mpg }),
  } as SmartSearchBody
}

export function backgroundGasBuddyPageLimit(prefs: Prefs): number {
  return (prefs.vehicle?.fuelType ?? prefs.fuelType) === 'regular' ? 3 : 5
}

/** Ask the browser only after a tap when permission was never granted, so the prompt has context. */
async function permissionState(): Promise<PermissionState | 'unknown'> {
  try {
    return (await navigator.permissions?.query({ name: 'geolocation' }))?.state ?? 'unknown'
  } catch {
    return 'unknown'
  }
}

export function locate(): Promise<Origin> {
  return new Promise((resolve, reject) => {
    if (!window.isSecureContext || !('geolocation' in navigator)) {
      reject(new Error('unsupported'))
      return
    }
    navigator.geolocation.getCurrentPosition(
      (position) => resolve({ lat: position.coords.latitude, lng: position.coords.longitude }),
      (error) => reject(new Error(error.code === 1 ? 'denied' : error.code === 3 ? 'location_timeout' : 'unavailable')),
      { enableHighAccuracy: true, timeout: 60000, maximumAge: 120000 },
    )
  })
}

export function haversineDistanceMeters(a: Origin, b: Origin): number {
  const R = 6371e3
  const dLat = ((b.lat - a.lat) * Math.PI) / 180
  const dLng = ((b.lng - a.lng) * Math.PI) / 180
  const lat1 = (a.lat * Math.PI) / 180
  const lat2 = (b.lat * Math.PI) / 180
  const sinDlat = Math.sin(dLat / 2)
  const sinDlng = Math.sin(dLng / 2)
  const aVal = sinDlat * sinDlat + Math.cos(lat1) * Math.cos(lat2) * sinDlng * sinDlng
  return R * 2 * Math.atan2(Math.sqrt(aVal), Math.sqrt(1 - aVal))
}

/**
 * One fuel decision transaction: locate once, refresh visible prices on a bounded interval, then rerank
 * locally-held snapshots with zero upstream calls. No polling in hidden tabs; manual refresh still respects the shared price freshness window and provider budgets.
 */
export function useFuelSession(prefs: Prefs, active = true) {
  const fuel = effectiveFuel(prefs)
  const rankKey = JSON.stringify([rankOptions(prefs), prefs.vehicle?.id ?? null])
  const searchKey = JSON.stringify([fuel, prefs.tripMode, prefs.destination, prefs.searchRadiusMiles])
  const [restored] = useState(() => loadFuelSession(searchKey, rankKey))
  const [phase, setPhase] = useState<Phase>(restored ? 'ready' : 'idle')
  const [error, setError] = useState<SessionError | null>(null)
  const [result, setResult] = useState<SmartResult | null>(restored?.result ?? null)
  const [locationPermission, setLocationPermission] = useState<PermissionState | 'unknown'>('unknown')
  const [originKind, setOriginKind] = useState<'device' | 'manual' | null>(restored?.originKind ?? null)
  const [originLabel, setOriginLabel] = useState<string | null>(restored?.originLabel ?? null)
  const resultRef = useRef<SmartResult | null>(restored?.result ?? null)
  const [origin, setOrigin] = useState<Origin | null>(restored?.origin ?? null)
  const [reranking, setReranking] = useState(false)
  const [expired, setExpired] = useState(() => !!restored && Date.parse(restored.result.snapshot.expires_at) <= Date.now())
  const [offline, setOffline] = useState(navigator.onLine === false)
  const [refreshing, setRefreshing] = useState(false)
  const [completing, setCompleting] = useState(false)
  const lastTrackedOrigin = useRef<Origin | null>(restored?.origin ?? null)
  const lastCheck = useRef(restored?.checkedAt ?? 0)
  const needsRecoveryCheck = useRef(expired)
  const retryDelay = useRef(120000)
  const locationRequest = useRef(0)
  const sequence = useRef(0)
  const beginRequest = useCallback(() => {
    const id = ++sequence.current
    const abort = new AbortController()
    return { abort, stale: () => id !== sequence.current || abort.signal.aborted }
  }, [])
  const activeJob = useRef<string | null>(null)
  const controller = useRef<AbortController | null>(null)
  const rerankController = useRef<AbortController | null>(null)
  const prefsRef = useRef(prefs)

  useEffect(() => {
    prefsRef.current = prefs
  }, [prefs])

  // Ranking choices rerank the held snapshot. Vehicle or fuel changes need new prices.
  const lastRankKey = useRef(rankKey)
  const lastSearchKey = useRef(searchKey)

  useEffect(() => {
    if (phase === 'ready' && result && origin && originKind &&
        lastSearchKey.current === searchKey && lastRankKey.current === rankKey) {
      saveFuelSession({ result, origin, originKind, originLabel, searchKey, rankKey, checkedAt: lastCheck.current })
    }
  }, [phase, result, origin, originKind, originLabel, searchKey, rankKey])

  const search = useCallback(async (at: Origin, force = false, background = false) => {
    controller.current?.abort()
    rerankController.current?.abort()
    setReranking(false)
    lastTrackedOrigin.current = at
    const { abort, stale } = beginRequest()
    controller.current = abort
    const hasExistingResult = !!resultRef.current
    if (!hasExistingResult && !background) {
      setPhase('searching')
      clearFuelSession()
    }
    setRefreshing(true)
    setCompleting(true)
    lastCheck.current = Date.now()
    setError(null)
    try {
      const requestedPrefs = prefsRef.current
      const currentFuel = effectiveFuel(requestedPrefs)
      const body = searchBody(requestedPrefs, at)
      const held = resultRef.current
      const trip = held?.snapshot.query
      const sameSearch = trip && trip.origin.lat === at.lat && trip.origin.lng === at.lng &&
        trip.radius_meters === body.radius_meters && trip.trip_mode === body.trip_mode &&
        JSON.stringify(trip.destination ?? null) === JSON.stringify(body.destination ?? null) &&
        trip.fuel_type === currentFuel
      const canRefreshPrices = (force || background) && held && sameSearch && Date.parse(held.snapshot.expires_at) > Date.now()
      let next: SmartResult
      if (canRefreshPrices) {
        try {
          next = await api.refreshPrices(held.snapshot, held.signature, rankOptions(requestedPrefs), abort.signal)
        } catch (caught) {
          if (stale()) return
          // Expired/restart-invalid signatures need one new transaction, not an upstream retry loop.
          if (!(caught instanceof ApiError) || caught.status !== 409 ||
              !['snapshot_expired', 'invalid_snapshot_signature'].includes(caught.code)) throw caught
          next = await api.search({ ...body, force_refresh: false }, abort.signal)
        }
      } else {
        next = await progressiveSearch(
          { ...body, force_refresh: force },
          abort.signal,
          activeJob,
          (revision) => {
            if (stale()) return
            resultRef.current = revision
            setResult(revision)
            setExpired(false)
            setPhase('ready')
          },
        )
      }
      if (stale()) return
      lastRankKey.current = JSON.stringify([rankOptions(requestedPrefs), requestedPrefs.vehicle?.id ?? null])
      resultRef.current = next
      setResult(next)
      setExpired(false)
      retryDelay.current = 120000
      setPhase('ready')
      const enhance = async () => {
        // Optional enrichment transfers another full snapshot. Keep it user-initiated on slow/data-saving links.
        if (navigator.onLine === false || constrainedConnection() || next.snapshot.route_discovery?.scope === 'sampled_route') return
        let latest = next
        const coldOnePageSearch = !canRefreshPrices && !next.snapshot.route_discovery && next.snapshot.acquisition_options?.gasbuddy_page_limit === 1
        if (coldOnePageSearch) {
          try {
            latest = await api.search({
              ...body,
              gasbuddy_page_limit: backgroundGasBuddyPageLimit(requestedPrefs),
              force_refresh: false,
            }, abort.signal)
            if (stale()) return
            resultRef.current = latest
            setResult(latest)
          } catch {
            // Non-fatal: keep the fast one-page result if background coverage fails.
          }
        }
        if (stale() || !latest.ranking?.results.some((r) => r.route.source === 'straight_line_estimate')) return
        void api.routes(latest.snapshot, latest.signature, abort.signal, 3)
          .then((routed) => {
            if (!stale() && routed.ranking) {
              resultRef.current = routed
              setResult(routed)
            }
          })
          .catch(() => {
            // Non-fatal: straight-line estimated ranking remains active if Google Maps route enrichment fails
          })
      }
      void enhance()
    } catch (caught) {
      if (stale()) return
      const apiError = caught instanceof ApiError ? caught : new ApiError(0, 'unexpected_error')
      setError({ kind: 'api', code: apiError.code, retryAfterSeconds: apiError.retryAfterSeconds, at: Date.now() })
      retryDelay.current = Math.min(600000, retryDelay.current * 2)
      setPhase(background && resultRef.current ? 'ready' : 'error')
    } finally {
      if (!stale()) { setRefreshing(false); setCompleting(false) }
    }
  }, [beginRequest])

  const start = useCallback(
    async (options: { override?: Origin; label?: string; userInitiated?: boolean } = {}) => {
      const request = ++locationRequest.current
      const { override, userInitiated = false } = options
      if (navigator.onLine === false) {
        setError({ kind: 'api', code: 'network_unavailable', at: Date.now() })
        setPhase(resultRef.current ? 'ready' : 'error')
        return
      }
      if (override) {
        setOriginKind('manual')
        setOriginLabel(options.label ?? null)
        setOrigin(override)
        await search(override)
        return
      }
      setPhase('locating')
      setError(null)
      // Preserve the tap's user activation when opening the browser prompt.
      const requested = userInitiated ? locate().then((at) => ({ at }), (caught: unknown) => ({ caught })) : null
      const permission = userInitiated ? 'unknown' : await permissionState()
      if (request !== locationRequest.current) return
      setLocationPermission(permission)
      if (!userInitiated && (permission === 'prompt' || permission === 'denied')) {
        setError({ kind: 'location', code: permission === 'denied' ? 'denied' : 'prompt', at: Date.now() })
        setPhase(resultRef.current ? 'ready' : 'error')
        return
      }
      try {
        const response = requested ? await requested : { at: await locate() }
        if ('caught' in response) throw response.caught
        const at = response.at
        if (request !== locationRequest.current) return
        setLocationPermission('granted')
        setOriginKind('device')
        setOriginLabel(null)
        setOrigin(at)
        await search(at)
      } catch (caught) {
        if (request !== locationRequest.current) return
        setError({ kind: 'location', code: caught instanceof Error ? caught.message : 'unavailable', at: Date.now() })
        setPhase(resultRef.current ? 'ready' : 'error')
        void permissionState().then((state) => {
          if (request !== locationRequest.current) return
          setLocationPermission(state)
          if (state === 'prompt') setError({ kind: 'location', code: 'permission_pending', at: Date.now() })
        })
      }
    },
    [search],
  )

  const refresh = useCallback(() => (origin ? search(origin, true) : start({ userInitiated: true })), [origin, search, start])

  const addStation = useCallback(async (text: string, placeId: string) => {
    const held = resultRef.current
    if (!held) throw new ApiError(409, 'snapshot_expired')
    controller.current?.abort()
    rerankController.current?.abort()
    const { abort, stale } = beginRequest()
    controller.current = abort
    setReranking(false)
    setCompleting(false)
    setRefreshing(true)
    try {
      const next = await api.addStation(held.snapshot, held.signature, text, placeId, abort.signal)
      if (stale()) throw new DOMException('Aborted', 'AbortError')
      resultRef.current = next
      setResult(next)
      setExpired(false)
      setError(null)
      setPhase('ready')
    } catch (caught) {
      if (stale()) throw new DOMException('Aborted', 'AbortError')
      if (caught instanceof ApiError && caught.status === 409) setExpired(true)
      throw caught
    } finally {
      if (!stale()) setRefreshing(false)
    }
  }, [beginRequest])

  const expandRoutes = useCallback(async () => {
    if (!result) return
    controller.current?.abort()
    rerankController.current?.abort()
    setReranking(false)
    const { abort, stale } = beginRequest()
    controller.current = abort
    setPhase('searching'); setError(null)
    try {
      const next = await api.routes(result.snapshot, result.signature, abort.signal, 100)
      if (stale()) return
      resultRef.current = next
      setResult(next); setPhase('ready')
    } catch (caught) {
      if (stale()) return
      if (caught instanceof ApiError && caught.status === 409) setExpired(true)
      else setError({ kind: 'api', code: caught instanceof ApiError ? caught.code : 'unexpected_error', at: Date.now() })
      setPhase('ready')
    }
  }, [beginRequest, result])

  useEffect(() => {
    if (searchKey !== lastSearchKey.current) {
      lastSearchKey.current = searchKey
      lastRankKey.current = rankKey
      if (!origin || phase === 'idle') return
      const timer = window.setTimeout(() => { void search(origin) }, 0)
      return () => window.clearTimeout(timer)
    }
    if (rankKey === lastRankKey.current || !result || phase !== 'ready' || navigator.onLine === false) return
    const { abort, stale } = beginRequest()
    rerankController.current?.abort()
    rerankController.current = abort
    const timer = window.setTimeout(async () => {
      if (stale() || !navigator.onLine) return
      // A late enrichment or partial revision must not replace the updated ranking.
      controller.current?.abort()
      setRefreshing(false)
      setCompleting(false)
      lastRankKey.current = rankKey
      setReranking(true)
      try {
        const options = rankOptions(prefsRef.current)
        let next = await api.rerank(result.snapshot, result.signature, options, abort.signal)
        if (stale()) return
        const reason = next.acquisition_needed?.reason
        if (reason === 'payment_unavailable' || reason === 'stale_quotes') {
          if (!navigator.onLine) throw new ApiError(0, 'network_unavailable')
          // The backend requested a price-only refresh. Preserve the signed trip and reusable routes.
          next = await api.refreshPrices(next.snapshot, next.signature, options, abort.signal)
          if (stale()) return
          lastCheck.current = Date.now()
          setExpired(false)
        }
        resultRef.current = next
        setResult(next)
        setError(null)
      } catch (caught) {
        if (stale()) return
        if (caught instanceof ApiError && caught.status === 409) setExpired(true)
        else if (caught instanceof ApiError)
          setError({ kind: 'api', code: caught.code, retryAfterSeconds: caught.retryAfterSeconds, at: Date.now() })
      } finally {
        if (!stale()) setReranking(false)
      }
    }, 250)
    return () => {
      window.clearTimeout(timer)
      abort.abort()
    }
  }, [beginRequest, rankKey, searchKey, result, origin, phase, search])

  useEffect(() => {
    if (!result) return
    const remaining = Date.parse(result.snapshot.expires_at) - Date.now()
    const timer = window.setTimeout(() => setExpired(true), Math.max(0, remaining))
    return () => window.clearTimeout(timer)
  }, [result])

  useEffect(() => {
    const changed = () => {
      setOffline(navigator.onLine === false)
      if (navigator.onLine !== false) needsRecoveryCheck.current = true
    }
    window.addEventListener('online', changed)
    window.addEventListener('offline', changed)
    return () => { window.removeEventListener('online', changed); window.removeEventListener('offline', changed) }
  }, [])

  useEffect(() => {
    if (!active || !origin || !result || result.snapshot.route_discovery || phase !== 'ready') return
    const check = () => {
      if (document.visibilityState !== 'visible' || navigator.onLine === false || refreshing || reranking) return
      if (needsRecoveryCheck.current || Date.now() - lastCheck.current >= Math.max(retryDelay.current, constrainedConnection() ? 300000 : 120000)) {
        needsRecoveryCheck.current = false
        void search(origin, false, true)
      }
    }
    check()
    const timer = window.setInterval(check, 60000)
    document.addEventListener('visibilitychange', check)
    return () => { window.clearInterval(timer); document.removeEventListener('visibilitychange', check) }
  }, [active, origin, result, phase, refreshing, reranking, search, offline])

  // Dynamic movement tracking: when moving with device GPS, recalculate routes & ranks in background
  useEffect(() => {
    if (
      !active ||
      originKind !== 'device' ||
      result?.snapshot.route_discovery ||
      !origin ||
      phase !== 'ready' ||
      typeof navigator === 'undefined' ||
      !('geolocation' in navigator) ||
      typeof navigator.geolocation?.watchPosition !== 'function'
    ) {
      return
    }

    let watchId: number | null = null
    try {
      watchId = navigator.geolocation.watchPosition(
        (position) => {
          const newOrigin: Origin = {
            lat: position.coords.latitude,
            lng: position.coords.longitude,
          }
          const base = lastTrackedOrigin.current ?? origin
          const distance = haversineDistanceMeters(base, newOrigin)
          // 400m movement threshold (~0.25 mi) avoids jitter while capturing meaningful route change
          if (distance >= 400 && Date.now() - lastCheck.current >= (constrainedConnection() ? 120000 : 30000) && document.visibilityState === 'visible' && !refreshing && !reranking) {
            lastTrackedOrigin.current = newOrigin
            setOrigin(newOrigin)
            void search(newOrigin, false, true)
          }
        },
        () => {
          // Transient watchPosition error in background is non-fatal
        },
        { enableHighAccuracy: true, maximumAge: 30000, timeout: 20000 },
      )
    } catch {
      // Ignored if watchPosition throws in non-supporting runtime
    }

    return () => {
      if (watchId !== null && typeof navigator.geolocation?.clearWatch === 'function') {
        navigator.geolocation.clearWatch(watchId)
      }
    }
  }, [active, originKind, origin, phase, refreshing, reranking, result?.snapshot.route_discovery, search])

  useEffect(() => () => {
    sequence.current++
    locationRequest.current++
    controller.current?.abort()
    rerankController.current?.abort()
  }, [])

  return { phase, error, result, origin, originKind, originLabel, locationPermission, reranking, refreshing, completing, expired, offline, start, refresh, expandRoutes, addStation }
}
