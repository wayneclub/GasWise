import type { SmartSnapshot } from '../../shared/api'
import { useI18n } from '../../shared/ui'
import { age, sourceLabel } from '../../entities/recommendation'

const SOURCE = { maps: 'google_maps_web', gasbuddy: 'gasbuddy_web', waze: 'waze' } as Record<string, string>

export function SharedCacheStatus({ caches }: { caches: SmartSnapshot['source_cache'] }) {
  const { t } = useI18n()
  return <>{Object.entries(caches ?? {}).map(([source, cache]) => <p key={source} className={cache.state === 'stale' ? 'text-caution' : ''}>
    {t(cache.state === 'stale' ? 'cache.sharedStale' : 'cache.sharedFresh', {
      source: sourceLabel(SOURCE[source] ?? source), age: age(cache.checked_at, t),
    })}
  </p>)}</>
}
