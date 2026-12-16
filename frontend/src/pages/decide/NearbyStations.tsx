import { TopTierBadge } from '../../entities/station'
import { CopyAddress } from '../../shared/ui'
import { SourcePill } from '../../widgets/station-details'
import { useState } from 'react'
import type { SmartResult } from '../../shared/api'
import { TextInput, Button } from '../../shared/ui'
import { useI18n } from '../../shared/ui'
import { comparisonPrice, perGallon } from '../../entities/recommendation'
import type { NavApp, Prefs } from '../../entities/profile'
import { reasonKey } from '../../entities/station'
import { ExcludedStations } from './ExcludedStations'
import { StationDetails, StationRating } from '../../widgets/station-details'
import type { StationSummary } from '../../entities/station'
import { FavoriteButton } from '../../entities/favorites'

export function NearbyStations({ result, navApp, onExpandRoutes, allowUnknownPayment, onUnknownPayment, prefs }: { prefs?: Prefs; allowUnknownPayment?: boolean; onUnknownPayment?: (value: boolean) => void; result: SmartResult; navApp: NavApp; onExpandRoutes?: () => void }) {
  const { t } = useI18n()
  const [query, setQuery] = useState('')
  const [visible, setVisible] = useState(8)
  const [selected, setSelected] = useState<string | null>(null)
  const rows = result.ranking?.results ?? []
  const stations = new Map<string, StationSummary>()
  for (const s of result.snapshot.inventory ?? []) stations.set(`google_places:${s.place_id}`, { ...s, canonical_id: `google_places:${s.place_id}` })
  const coverage = result.coverage
  for (const [index, s] of result.snapshot.stations.entries()) {
    const key = s.canonical_id ?? `${s.source}:${s.id}`
    if (coverage?.quote_indices && coverage.quote_indices[key] !== index) continue
    const old = stations.get(key)
    if (!old?.price_per_gallon || (s.payment_type !== 'unknown' && old.payment_type === 'unknown')) stations.set(key, { ...old, ...s })
  }
  for (const row of rows) stations.set(row.station.canonical_id ?? `${row.station.source}:${row.station.id}`, row.station)
  // Filter after merging every source: an unpriced Maps discovery may have a
  // real Waze/GasBuddy quote. Keep discovery metadata for closure checks/counts.
  for (const [key, candidate] of stations) {
    if (prefs?.excludedStations.includes(key) || prefs?.excludedBrands.some(brand => (` ${candidate.name.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ")} `).includes(` ${brand.toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ")} `))) { stations.delete(key); continue }
    const price = Number(candidate.price_per_gallon)
    if (!Number.isFinite(price) || price <= 0) stations.delete(key)
  }
  const excluded = [...stations].filter(([,s]) => s.open_now !== true || ['temporarily_closed', 'permanently_closed'].includes(s.business_status ?? ''))
  for (const [key, candidate] of stations) if (candidate.open_now !== true || ['temporarily_closed', 'permanently_closed'].includes(candidate.business_status ?? '')) stations.delete(key)
  const matches = [...stations].filter(([, s]) => `${s.name} ${s.address}`.toLowerCase().includes(query.trim().toLowerCase()))
  const station = selected ? stations.get(selected) : undefined
  const row = rows.find((r) => (r.station.canonical_id ?? `${r.station.source}:${r.station.id}`) === selected)
  return <details className="rounded-box border border-line bg-surface p-4"><summary className="cursor-pointer text-sm font-semibold">{t('station.all', { count: stations.size })}</summary><section className="mt-3 flex flex-col gap-3">

    <label className="flex flex-col gap-2 text-sm">{t('stations.search')}<TextInput type="search" value={query} onChange={e => { setQuery(e.target.value); setVisible(8) }} /></label>
    {query.trim() && ![...stations.values()].some(s => `${s.name} ${s.address}`.toLowerCase().includes(query.trim().toLowerCase())) ? <p role="status">{t('stations.empty')}</p> : null}
    <p className="text-xs leading-relaxed text-muted">{t('station.allNote')}</p>
    {coverage ? <div className="rounded-control bg-sunken p-3 text-sm text-muted">
      <dl className="grid grid-cols-4 gap-2 text-center">{(['found', 'priced', 'eligible', 'routed'] as const).map((key) => <div key={key}><dd className={key === 'routed' ? 'num text-xl font-semibold text-accent' : 'num text-xl font-semibold text-ink'}>{key === 'found' ? coverage.discovered : key === "routed" ? coverage.routed + (coverage.estimated ?? 0) : coverage[key]}</dd><dt className="mt-1 text-[11px]">{t(key === 'routed' ? 'coverage.compared' : `coverage.${key}`)}</dt></div>)}</dl>
      <details className="mt-2"><summary className="cursor-pointer font-medium text-ink">{t('coverage.why')}</summary>
        {onUnknownPayment ? <label className="mt-3 flex cursor-pointer items-center gap-2 text-xs"><input type="checkbox" checked={allowUnknownPayment ?? false} onChange={(event) => onUnknownPayment(event.target.checked)}/>{t('prefs.unconfirmed')}</label> : null}
        <ul className="mt-2 space-y-1">{Object.entries(coverage.exclusions).map(([reason, count]) => <li key={reason}>{t(reasonKey(reason))}: {count}</li>)}</ul>
      </details>
    </div> : null}
    {coverage && coverage.eligible > coverage.routed && (result.snapshot.routes?.length ?? 0) < 100 && onExpandRoutes ? <Button variant="secondary" onClick={onExpandRoutes}>{t('coverage.moreRoutes')}</Button> : null}
    <ExcludedStations records={excluded} result={result} />
    <div className="grid grid-cols-[minmax(0,1fr)] gap-3 sm:grid-cols-2 lg:grid-cols-1">
      {matches.slice(0, visible).map(([key, s]) => <article key={key} className="rounded-box border border-line bg-surface p-4">
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 flex-wrap items-center gap-1.5">
            {s.id ? <FavoriteButton station={s as any} size={16} className="!size-7 shrink-0 -ml-1" /> : null}
            <h3 className="font-medium">{s.name}</h3>
            {s.top_tier_brand ? <TopTierBadge brand={s.top_tier_brand} /> : null}
          </div>
          <span className="shrink-0 text-sm num">{perGallon(comparisonPrice({ ...s, price_per_gallon: s.price_per_gallon! }))}</span>
        </div>
        {s.comparison_price_per_gallon ? <span className="text-[10px] text-caution">{t('payment.estimated')}</span> : null}
        <CopyAddress address={s.address} className="mt-1 w-full text-xs text-muted" /><div className="mt-1"><SourcePill source={s.source ?? ''}/></div>
        <div className="mt-2"><StationRating station={s} /></div>
        {s.price_per_gallon ? <p className="mt-1 text-xs text-muted">{t(s.payment_type === 'cash' ? 'prefs.cash' : s.payment_type === 'credit' ? 'prefs.card' : 'station.unknownPayment')}</p> : null}
        <p className="mt-2 text-xs text-muted">{t(reasonKey(coverage?.station_statuses[key] ?? 'routed'))}</p>
        <Button variant="ghost" className="mt-2 h-8 px-0 text-sm" aria-label={`${t('station.view')} ${s.name}`} onClick={() => setSelected(key)}>{t('station.view')}</Button>
      </article>)}
    </div>
    {matches.length > visible ? <Button variant="secondary" onClick={() => setVisible((count) => count + 12)}>{t('station.more', { count: matches.length - visible })}</Button> : null}
    {station ? <StationDetails open onClose={() => setSelected(null)} station={station} row={row} navApp={navApp} status={coverage?.station_statuses[selected!]} tripMode={result.snapshot.query.trip_mode} /> : null}
  </section></details>
}
