import { lookupOfflineStations, useOfflineStations } from '../../entities/offline'
import { MagnifyingGlassIcon } from '@phosphor-icons/react'
import { useEffect, useId, useRef, useState } from 'react'
import { ApiError, api } from '../../shared/api'
import type { OfflineStation, SmartResult, StationSearchCandidate } from '../../shared/api'
import { Button, TextInput } from '../../shared/ui'
import { useI18n, type MessageKey } from '../../shared/ui'
import { age, fuelKey, minutes, perGallon, usd } from '../../entities/recommendation'
import { reasonKey } from '../../entities/station'

function errorKey(error: unknown): MessageKey {
  if (error instanceof ApiError) {
    if (error.status === 409) return 'stationSearch.expired'
    if (error.code === 'station_comparison_limit') return 'stationSearch.limit'
    if (error.code === 'station_search_selection_expired') return 'stationSearch.selectionExpired'
  }
  return 'stationSearch.error'
}

export function NamedStationSearch({ result, disabled, offline = false, onAdd }: {
  result: SmartResult | null
  offline?: boolean
  disabled: boolean
  onAdd: (text: string, placeId: string) => Promise<void>
}) {
  const { t } = useI18n()
  const offlineStore = useOfflineStations()
  const [offlineVisible, setOfflineVisible] = useState(5)
  const [offlineResults, setOfflineResults] = useState<OfflineStation[] | null>(null)
  const id = useId()
  const [text, setText] = useState('')
  const [searchedText, setSearchedText] = useState('')
  const [candidates, setCandidates] = useState<StationSearchCandidate[]>([])
  const [pending, setPending] = useState(false)
  const [adding, setAdding] = useState<string | null>(null)
  const [message, setMessage] = useState<MessageKey | null>(null)
  const controller = useRef<AbortController | null>(null)
  useEffect(() => () => controller.current?.abort(), [])
  const ids = result?.snapshot.query.comparison_station_ids ?? []
  const selected = (result?.snapshot.inventory ?? []).filter(s => ids.includes(`google_places:${s.place_id}`))

  async function search() {
    if (text.trim().length < 2) return
    if (offline) {
      setMessage(null)
      setOfflineVisible(5)
      setOfflineResults(offlineStore.pack ? lookupOfflineStations(offlineStore.pack, text) : [])
      return
    }
    if (!result || disabled) return
    controller.current?.abort()
    const abort = new AbortController()
    controller.current = abort
    setPending(true)
    setMessage(null)
    setCandidates([])
    try {
      const found = await api.searchStations(result.snapshot, result.signature, text.trim(), abort.signal)
      if (abort.signal.aborted) return
      setCandidates(found.candidates ?? [])
      setSearchedText(text.trim())
      if (!found.candidates?.length) setMessage('stationSearch.empty')
    } catch (error) {
      if (!abort.signal.aborted) setMessage(errorKey(error))
    } finally {
      if (!abort.signal.aborted) setPending(false)
    }
  }

  async function add(candidate: StationSearchCandidate) {
    setAdding(candidate.place_id)
    setMessage(null)
    try {
      await onAdd(searchedText, candidate.place_id)
      setCandidates(current => current.filter(s => s.place_id !== candidate.place_id))
      setMessage('stationSearch.addedHint')
    } catch (error) {
      if (!(error instanceof DOMException && error.name === 'AbortError')) setMessage(errorKey(error))
    } finally {
      setAdding(null)
    }
  }

  return <section aria-labelledby={id} className="mb-5 min-w-0 rounded-box border border-line bg-surface p-4 sm:p-5">
    <h2 id={id} className="flex items-center gap-2 text-base font-semibold"><MagnifyingGlassIcon size={20} aria-hidden="true" />{t('stationSearch.title')}</h2>
    <p className="mt-2 text-sm leading-relaxed text-muted">{t('stationSearch.hint')}</p>
    <form className="mt-3 flex flex-col gap-2 sm:flex-row" onSubmit={e => { e.preventDefault(); void search() }}>
      <label className="min-w-0 flex-1"><span className="sr-only">{t('stationSearch.title')}</span><TextInput
        type="search" maxLength={200} value={text} placeholder={t('stationSearch.placeholder')}
        disabled={!!adding} onChange={e => {
          controller.current?.abort(); setPending(false); setCandidates([]); setMessage(null); setText(e.target.value)
        }} /></label>
      <Button type="submit" disabled={(offline ? !offlineStore.pack : disabled) || pending || !!adding || text.trim().length < 2} className="shrink-0 whitespace-nowrap">{t(pending ? 'stationSearch.searching' : 'stationSearch.search')}</Button>
    </form>
    <div className="mt-3 flex flex-wrap gap-2">
      <Button variant="secondary" disabled={offline || !result || disabled || offlineStore.saving} className="max-w-full whitespace-normal" onClick={() => {
        if (!result) return
        setMessage(null)
        void offlineStore.download(result).then(() => setMessage('offline.saved')).catch(error => setMessage(error instanceof ApiError ? errorKey(error) : 'offline.failed'))
      }}>{t(offlineStore.saving ? 'offline.saving' : 'offline.download')}</Button>
      {offlineStore.pack ? <Button variant="ghost" onClick={() => { void offlineStore.clear().catch(() => setMessage('offline.failed')); setOfflineResults(null) }}>{t('offline.clear')}</Button> : null}
    </div>
    {offline && !offlineStore.pack ? <p className="mt-3 text-sm text-muted">{t('offline.unavailable')}</p> : null}
    {!result && !offline ? <p className="mt-2 text-xs text-muted">{t('stationSearch.needLocation')}</p> : null}
    {offline && offlineStore.pack ? <div className="mt-3 space-y-3">
      <p className="text-sm text-caution">{t('offline.context', { fuel: t(fuelKey(offlineStore.pack.fuel_type)), gallons: offlineStore.pack.gallons, payment: t(offlineStore.pack.payment_type === 'cash' ? 'prefs.cash' : offlineStore.pack.payment_type === 'credit' ? 'prefs.card' : 'prefs.all') })}</p>
      <p className="text-xs text-muted">{t('age.updated', { age: age(offlineStore.pack.generated_at, t) })}</p>
      {(offlineResults ?? offlineStore.pack.stations).slice(0, offlineVisible).map(station => <article key={station.key} className="rounded-control bg-sunken p-3">
        <h3 className="break-words font-semibold">{station.name}</h3><p className="mt-1 break-words text-xs text-muted">{station.address}</p>
        {station.price_per_gallon ? <p className="mt-2 text-sm">{perGallon(station.price_per_gallon)}/gal · {t('age.updated', { age: age(station.price_updated_at, t) })}</p> : null}
        {station.total_cost && station.extra_travel_minutes ? <p className="mt-2 text-sm">{t('stationSearch.total', { cost: usd(station.total_cost), time: minutes(station.extra_travel_minutes, t) })}</p> : <p className="mt-2 text-sm text-muted">{t(reasonKey(station.status))}</p>}
        {station.payment_type ? <p className="mt-1 text-xs text-muted">{t(station.payment_type === 'cash' ? 'prefs.cash' : station.payment_type === 'credit' ? 'prefs.card' : 'station.unknownPayment')}</p> : null}
        {station.membership_required ? <p className="mt-1 text-xs text-caution">{t('station.member', { name: station.membership_required })}</p> : null}
        {station.estimated_route ? <p className="mt-1 text-xs text-caution">{t('coverage.estimated_route')}</p> : null}
        {station.additional_cost_vs_cheapest != null && offlineStore.pack?.reference_station_name ? <p className="mt-1 text-xs text-muted">{t('offline.difference', { name: offlineStore.pack.reference_station_name, amount: usd(station.additional_cost_vs_cheapest) })}</p> : null}
      </article>)}
      {(offlineResults ?? offlineStore.pack.stations).length > offlineVisible ? <Button variant="secondary" onClick={() => setOfflineVisible(count => count + 10)}>{t('station.more', { count: (offlineResults ?? offlineStore.pack.stations).length - offlineVisible })}</Button> : null}
      {offlineResults?.length === 0 ? <p role="status" className="text-sm text-muted">{t('offline.empty')}</p> : null}
    </div> : null}
    {message ? <p role="status" className="mt-3 text-sm text-muted">{t(message)}</p> : null}
    <ul className="mt-3 flex flex-col gap-3">
      {candidates.map(candidate => <li key={candidate.place_id} className="flex min-w-0 flex-col gap-2 rounded-control bg-sunken p-3 sm:flex-row sm:items-center sm:justify-between">
        <div className="min-w-0"><h3 className="break-words text-sm font-semibold">{candidate.name}</h3><p className="mt-1 break-words text-xs text-muted">{candidate.address}</p></div>
        <Button variant="secondary" disabled={offline || disabled || !!adding || ids.includes(`google_places:${candidate.place_id}`)} className="shrink-0 whitespace-nowrap" onClick={() => void add(candidate)}>{t(adding === candidate.place_id ? 'stationSearch.adding' : ids.includes(`google_places:${candidate.place_id}`) ? 'stationSearch.added' : 'stationSearch.add')}</Button>
      </li>)}
      {selected.map(candidate => {
        const key = `google_places:${candidate.place_id}`
        const row = result?.ranking?.results.find(r => (r.station.canonical_id ?? `${r.station.source}:${r.station.id}`) === key)
        const status = result?.coverage?.station_statuses[key] ?? 'no_matching_fuel_price'
        return <li key={key} className="min-w-0 rounded-control bg-sunken p-3">
          <div className="flex flex-wrap items-center justify-between gap-2"><h3 className="break-words text-sm font-semibold">{candidate.name}</h3><span className="text-xs text-accent">{t('stationSearch.added')}</span></div>
          <p className="mt-1 break-words text-xs text-muted">{candidate.address}</p>
          {row?.route.source === 'straight_line_estimate' ? <p className="mt-2 text-xs text-caution">{t('coverage.estimated_route')}</p> : null}
          {row ? <p className="mt-2 text-sm">{t('stationSearch.total', { cost: usd(row.actual_fuel_cost), time: minutes(row.extra_travel_minutes, t) })}</p> : <p className="mt-2 text-sm text-caution">{t(reasonKey(status))}</p>}
        </li>
      })}
    </ul>
  </section>
}
