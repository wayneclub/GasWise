import { useState } from 'react'
import { Field, TextInput } from '../../shared/ui'
import { useI18n } from '../../shared/ui'
import type { Prefs } from '../../entities/profile'
import { loadFuelSession } from '../../entities/profile'

const BRANDS = ['Shell', 'Chevron', 'Costco', 'ARCO', 'Mobil', 'Exxon', '76', 'Valero', 'Sinclair', 'Texaco', 'BP', 'Circle K', 'Speedway', '7-Eleven', "Sam's Club"]

export function StationPreferences({ prefs, update }: { prefs: Prefs; update: (change: Partial<Prefs>) => void }) {
  const { t } = useI18n()
  const [query, setQuery] = useState('')
  const [brand, setBrand] = useState('')
  const stations = [...new Map((loadFuelSession()?.result.snapshot.stations ?? []).map(s => [s.canonical_id ?? `${s.source}:${s.id}`, s])).entries()]
  const brands = [...new Set([...BRANDS, ...(brand.trim() ? [brand.trim()] : []), ...prefs.preferredBrands, ...prefs.excludedBrands])].sort()
  return <div className="flex min-w-0 flex-col gap-4 border-t border-line pt-5">
    <h3 className="font-semibold">{t('stations.preferences')}</h3>
    <p className="text-sm text-muted">{t('stations.hint')}</p>
    <Field label={t('stations.brandSearch')}><TextInput type="search" aria-label={t('stations.brandSearch')} value={brand} onChange={e => setBrand(e.target.value)} /></Field>
    <div className="max-h-80 overflow-auto">
      {brands.filter(b => b.toLowerCase().includes(brand.toLowerCase())).map(b => <label key={b} className="flex min-h-14 flex-wrap items-center justify-between gap-2 py-2">
        <span>{b}</span><select aria-label={b} className="min-h-11 max-w-full rounded-control border border-line bg-surface px-3 text-sm" value={prefs.excludedBrands.includes(b) ? 'exclude' : prefs.preferredBrands.includes(b) ? 'prefer' : 'normal'} onChange={e => update({ excludedBrands: [...prefs.excludedBrands.filter(v => v !== b), ...(e.target.value === 'exclude' ? [b] : [])], preferredBrands: [...prefs.preferredBrands.filter(v => v !== b), ...(e.target.value === 'prefer' ? [b] : [])] })}>
          <option value="normal">{t('stations.normal')}</option><option value="prefer">{t('stations.prefer')}</option><option value="exclude">{t('stations.exclude')}</option>
        </select>
      </label>)}
    </div>
    <Field label={t('stations.search')}><TextInput type="search" aria-label={t('stations.search')} value={query} onChange={e => setQuery(e.target.value)} /></Field>
    <p className="text-sm text-muted">{t('stations.scope')}</p>
    {stations.filter(([key, s]) => prefs.excludedStations.includes(key) || (query.trim() && `${s.name} ${s.address}`.toLowerCase().includes(query.trim().toLowerCase()))).map(([key, s]) => <label key={key} className="flex items-start gap-3 py-2"><input type="checkbox" className="mt-1 size-5 shrink-0" checked={prefs.excludedStations.includes(key)} onChange={e => update({ excludedStations: e.target.checked ? [...prefs.excludedStations, key] : prefs.excludedStations.filter(v => v !== key) })} /><span className="min-w-0 break-words">{s.name}<span className="block text-sm text-muted">{s.address}</span><span className="text-xs">{t('stations.exclude')}</span></span></label>)}
    {prefs.excludedStations.filter(key => !stations.some(([id]) => id === key)).map(key => <label key={key} className="flex items-start gap-3 break-all"><input type="checkbox" checked className="size-5 shrink-0" onChange={() => update({ excludedStations: prefs.excludedStations.filter(v => v !== key) })} />{key}</label>)}
    {query.trim() && !stations.some(([, s]) => `${s.name} ${s.address}`.toLowerCase().includes(query.trim().toLowerCase())) ? <p role="status" className="text-sm text-muted">{t('stations.empty')}</p> : null}
  </div>
}
