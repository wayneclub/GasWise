import { ShieldCheckIcon } from '@phosphor-icons/react'
import { useI18n } from '../../shared/ui'

export const TOP_TIER_LIST_URL = 'https://www.toptiergas.com/gasoline-brands/'

/** Brand-level license from the automaker-run TOP TIER program; not a government rating. */
export function TopTierBadge({ brand, size: _size = 'sm' }: { brand: string; size?: 'sm' | 'lg' }) {
  const { t } = useI18n()
  return <span role="img" title={t('topTier.note', { brand })} aria-label={t('topTier.label', { brand })} className="inline-flex shrink-0 items-center gap-0.5 rounded-full border border-accent/20 bg-accent-soft px-1.5 py-0 text-[9px] font-semibold tracking-wide text-accent">
    <ShieldCheckIcon size={10}/><span>TOP TIER</span>
  </span>
}
