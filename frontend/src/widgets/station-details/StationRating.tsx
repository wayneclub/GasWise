import { StarIcon } from '@phosphor-icons/react'
import type { StationSummary } from '../../entities/station'
import { useI18n } from '../../shared/ui'

export function StationRating({ station }: { station: StationSummary }) {
  const { t } = useI18n()
  return <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-[13px] text-muted">
    <span className="inline-flex items-center gap-1">
      <StarIcon size={14} weight={station.rating == null ? 'regular' : 'fill'} className={station.rating == null ? 'text-faint' : 'text-caution'} />
      {station.rating == null ? t('station.noRating') : station.review_count == null
        ? t('station.ratingOnly', { rating: station.rating.toFixed(1) })
        : t('station.rating', { rating: station.rating.toFixed(1), count: station.review_count })}
    </span>
  </p>
}
