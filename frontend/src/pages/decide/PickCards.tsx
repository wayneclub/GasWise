import { TopTierBadge } from '../../entities/station'
import { PaymentNotice } from '../../widgets/station-details'
import { CopyAddress } from '../../shared/ui'
import {googleStationUrl} from '../../entities/station'
import { StationSources } from '../../widgets/station-details'
import { RegionalPrice } from './RegionalPrice'
import {
  CaretDownIcon,
  CheckCircleIcon,
  ClockCounterClockwiseIcon,
  CoinsIcon,
  EqualsIcon,
  LightningIcon,
  NavigationArrowIcon,
  PlusIcon,
  TrophyIcon,
  WarningIcon,
} from '@phosphor-icons/react'
import { StationDetails, StationRating } from '../../widgets/station-details'
import { type ReactNode, useState } from 'react'
import type { RankedStation, StrategyKey } from '../../shared/api'
import { LinkButton } from '../../shared/ui'
import { type MessageKey, type Translate, useI18n } from '../../shared/ui'
import { comparisonPrice, age, gallons as gal, miles, minutes, perGallon, usd } from '../../entities/recommendation'
import { navigationUrl } from '../../entities/profile'
import { recordStationRefuel } from '../../entities/refuel'
import type { NavApp } from '../../entities/profile'
import { FavoriteButton } from '../../entities/favorites'
import { type Assessment, breakdown, openingLabel, type Pick, type Tradeoff } from '../../entities/recommendation'

const ICON = { best_value: TrophyIcon, cheapest_overall: CoinsIcon, fastest_stop: LightningIcon, on_my_route: NavigationArrowIcon }

function pickLabel(key: StrategyKey, assessment: Assessment, t: Translate): string {
  return key === 'best_value' && assessment.level !== 'high' ? t('pick.bestVerified') : t(`pick.${key}`)
}

function Breakdown({ row, rows, gallons }: { row: RankedStation; rows: RankedStation[]; gallons: number }) {
  const { t } = useI18n()
  const b = breakdown(row, rows, gallons)
  const line = 'flex items-baseline justify-between gap-4 py-1.5'
  return (
    <div className="text-[14px]">
      <div className={line}>
        <span className="num text-muted">{t('breakdown.purchase', { gallons: gal(b.gallons, t), price: perGallon(b.pricePerGallon) })}</span>
        <span className="num">{usd(b.purchase)}</span>
      </div>
      <div className={line}>
        <span className="num text-muted">{t('breakdown.detour', { distance: miles(row.detour_miles, t) })}</span>
        <span className="num">{usd(b.detourFuel)}</span>
      </div>
      {Number(row.credit_cashback_amount ?? 0) > 0 ? <div className={`${line} text-accent`}><span>{t('prefs.cashback')}</span><span className="num">−{usd(row.credit_cashback_amount)}</span></div> : null}
      <div className={`${line} border-t border-line font-medium`}>
        <span>{t('breakdown.total')}</span>
        <span className="num">{usd(b.total)}</span>
      </div>
      {b.reference ? (
        <>
          <div className={line}>
            <span className="text-muted">{t('breakdown.reference', { name: b.reference.name })}</span>
            <span className="num text-muted">{usd(b.reference.total)}</span>
          </div>
          <div className={`${line} font-medium`}>
            <span>{t('breakdown.difference')}</span>
            <span className={`num ${Number(b.reference.savings) > 0 ? 'text-accent' : ''}`}>
              {Number(b.reference.savings) > 0 ? t('breakdown.save', { amount: usd(b.reference.savings) }) : usd(b.reference.savings)}
            </span>
          </div>
        </>
      ) : null}
      {b.breakEven ? <p className="mt-2 text-[13px] text-muted">{t(b.breakEven.key, { gallons: gal(b.breakEven.gallons, t) })}</p> : null}
      <p className="mt-3 text-[12px] leading-snug text-faint">
        {t('breakdown.note', { mpg: row.mpg_used ? t('unit.mpg', { n: Number(row.mpg_used) }) : t('breakdown.yourMpg') })}
      </p>
    </div>
  )
}

/** Purchase plus the fuel burned driving to the station: the total the ranking actually compares. */
function CostEquation({ row, tripMode }: { row: RankedStation; tripMode: 'round_trip' | 'on_route' }) {
  const { t } = useI18n()
  const item = 'flex min-w-0 flex-col'
  return (
    <div className="mt-4 rounded-control bg-sunken px-3 py-2.5 text-[12px] text-muted">
      {row.route.source === "straight_line_estimate" ? <p className="text-xs text-caution">{t("coverage.estimated_route")}</p> : null}
      <div className="grid grid-cols-[minmax(0,1fr)_auto_minmax(0,1fr)_auto_minmax(0,1fr)] items-center gap-2">
      <span className={item}>{t(Number(row.credit_cashback_amount ?? 0) > 0 ? 'reward.netFill' : 'cost.fill')}<span className="num text-[14px] font-medium text-ink">{usd(row.net_purchase_cost ?? row.purchase_cost)}</span><span className="num whitespace-nowrap text-[11px] text-faint">{gal(Number(row.purchase_cost) / Number(comparisonPrice(row.station)), t)}</span></span>
      <PlusIcon size={12} className="shrink-0" />
      <span className={item}>
        {t(tripMode === 'on_route' ? 'cost.tripRoute' : 'cost.trip')}
        <span className="num text-[14px] font-medium text-ink">{usd(row.detour_fuel_cost)}</span>
        <span className="num whitespace-nowrap text-[11px] text-faint">{gal(Number(row.detour_fuel_gallons).toFixed(2), t)}</span>
      </span>
      <EqualsIcon size={12} className="shrink-0" />
      <span className={`${item} ml-auto text-right`}>{t('cost.total')}<span className="num text-[14px] font-semibold text-ink">{usd(row.actual_fuel_cost)}</span></span>
      </div>
      {Number(row.credit_cashback_amount ?? 0) > 0 ? <p className="mt-2 border-t border-line pt-2 text-accent">{t('reward.explanation', { purchase: usd(row.purchase_cost), reward: usd(row.credit_cashback_amount) })}</p> : null}
    </div>
  )
}

/** One line of money and time against the opposite extreme, so the trade-off is explicit. */
function Verdict({ pick, row, trade, tripMode }: { pick: Pick; row: RankedStation | null; trade: Tradeoff | null; tripMode: 'round_trip' | 'on_route' }) {
  const { t } = useI18n()
  const drive = t(tripMode === 'on_route' ? 'route.extraTime' : 'pick.roundTrip', { time: minutes(pick.recommendation.extra_travel_minutes, t) })
  const strong = (good: boolean) => `num font-semibold ${good ? 'text-accent' : 'text-ink'}`
  let parts: ReactNode[]
  let against: string | null = null
  if (trade) {
    parts = [
      <span key="money" className={strong(trade.heroIsCheaper)}>{t(trade.heroIsCheaper ? 'compare.save' : 'compare.more', { amount: usd(trade.saved) })}</span>,
      <span key="time" className={strong(!trade.heroIsCheaper)}>{t(trade.heroIsCheaper ? 'compare.adds' : 'compare.saves', { minutes: minutes(trade.minutes, t) })}</span>,
    ]
    against = t(trade.heroIsCheaper ? 'compare.vsQuickest' : 'compare.vsCheapest', { name: trade.name })
  } else if (row?.break_even && row.break_even.reference_station_id !== row.station.id) {
    const savings = Number(row.break_even.fuel_savings_at_requested_gallons)
    parts = [
      <span key="money" className={strong(savings > 0)}>{savings > 0 ? t('compare.save', { amount: usd(savings) }) : savings < 0 ? t('compare.more', { amount: usd(-savings) }) : t('compare.same')}</span>,
      <span key="drive" className="num text-muted">{drive}</span>,
    ]
    against = t('compare.vsQuickest', { name: row.break_even.reference_station_name })
  } else {
    const both = pick.keys.includes('cheapest_overall') && pick.keys.includes('fastest_stop')
    parts = [
      <span key="label" className="font-medium text-ink">{both ? t('compare.bestBoth') : t('pick.closest')}</span>,
      <span key="drive" className="num text-muted">{drive}</span>,
    ]
  }
  return (
    <div className="mt-4 rounded-control bg-sunken px-3 py-2.5 text-[14px]">
      <p className="flex flex-wrap items-baseline gap-x-1.5 gap-y-0.5">
        {parts.flatMap((part, i) => (i ? [<span key={`sep${i}`} aria-hidden="true" className="text-faint">·</span>, part] : [part]))}
      </p>
      {against ? <p className="mt-0.5 truncate text-[12px] text-muted">{against}</p> : null}
    </div>
  )
}

export function HeroPick({
  pick,
  assessment,
  rows,
  gallons,
  navApp,
  trade,
  tripMode = 'round_trip',
}: {
  pick: Pick
  assessment: Assessment
  rows: RankedStation[]
  gallons: number
  navApp: NavApp
  trade: Tradeoff | null
  tripMode?: 'round_trip' | 'on_route'
}) {
  const { t, locale } = useI18n()
  const [open, setOpen] = useState(false)
  const [detailsOpen, setDetailsOpen] = useState(false)
  const [recorded, setRecorded] = useState(false)
  const { station, row } = pick
  const opening = openingLabel(station)
  const Icon = ICON[pick.keys[0]]
  return (
    <section aria-labelledby="hero-pick" className="hero-pick rounded-box border border-line bg-surface shadow-raised">
      <div className="hero-spotlight rounded-box p-5 sm:p-6">
      <div className="flex items-center justify-between gap-3">
        <p className="flex items-center gap-1.5 text-[13px] font-medium text-muted">
          <Icon size={16} weight="fill" className="shrink-0 text-accent" />
          {pickLabel(pick.keys[0], assessment, t)}
        </p>
        <FavoriteButton station={station} />
      </div>

      <Verdict pick={pick} row={row} trade={trade} tripMode={tripMode} />

      <div className="mt-4 flex flex-wrap items-center gap-2"><h2 id="hero-pick" className="text-[26px] font-semibold leading-tight tracking-tight">
        <a href={googleStationUrl(station)} target="_blank" rel="noreferrer" className="underline decoration-line underline-offset-4">{station.name}</a>
      </h2>{station.top_tier_brand ? <TopTierBadge brand={station.top_tier_brand} /> : null}</div>
      <div className="mt-1 flex min-w-0 items-center gap-2 text-[13px] text-muted">
        <CopyAddress address={station.address} className="min-w-0 flex-1" />
        <span className="shrink-0"><StationRating station={station} /></span>
      </div>

      <p className="mt-5 flex items-baseline gap-1 whitespace-nowrap">
        <span className="num text-4xl font-semibold leading-none tracking-[-0.03em]">{perGallon(station.price_per_gallon)}</span>
        <span className="text-[16px] text-muted">{t('pick.perGallon')}</span>
      </p>
      {row ? (
        <p className="mt-2 text-[13px] text-muted">
          {t(station.comparison_price_per_gallon ? 'pick.assumedPaymentFor' : 'pick.totalFor', { gallons: gal(gallons, t) })} <span className="num font-medium text-ink">≈ {usd(row.purchase_cost)}</span>
        </p>
      ) : null}
      {row ? <p className="mt-1 text-xs text-faint">{t('pick.fillEstimate')}</p> : null}
      {station.comparison_price_per_gallon ? <p className="mt-1 text-xs text-[#ffe0a8]">{t('payment.estimate', { adjustment: usd(station.payment_price_adjustment), raw: perGallon(station.price_per_gallon) })}</p> : null}
      {assessment.positives.length || assessment.reasons.length ? <div className="mt-4 flex flex-wrap items-center gap-1.5">
        {assessment.positives.map((signal) => (
          <span key={signal.key} className="flex items-center gap-1 rounded-full bg-accent-soft px-2.5 py-1 text-xs font-medium text-accent">
            <CheckCircleIcon size={13} weight="fill" />
            {signal.key === 'hours.open' && locale === 'en' && opening.label ? opening.label : t(signal.key, signal.vars)}
          </span>
        ))}
        {assessment.reasons.map((reason) => (
          <span key={reason.key} title={t(reason.key, reason.vars)} className="flex items-center gap-1 rounded-full bg-caution-soft px-2.5 py-1 text-xs text-caution">
            <WarningIcon size={13} />
            {t(reason.key.replace('reason.', 'signal.') as MessageKey)}
          </span>
        ))}
      </div> : null}
      <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-faint">
        <span className="flex items-center gap-1">
          <ClockCounterClockwiseIcon size={13} />
          {station.price_updated_at ? t('age.updated', { age: age(station.price_updated_at, t) }) : t('age.unknown')}
        </span>
        <StationSources source={station.source} row={row} selectedOnly />
        <span>{t(station.payment_type === 'cash' ? 'prefs.cash' : station.payment_type === 'credit' ? 'prefs.card' : 'station.unknownPayment')}{station.membership_required ? ` · ${t('station.member', { name: station.membership_required })}` : ''}</span>
      </div>

      <PaymentNotice station={station} />
      <div className="mt-5 flex flex-col gap-2">
        <LinkButton
          href={navigationUrl(navApp, station.location.lat, station.location.lng)}
          onClick={() => {
            void recordStationRefuel(station, {
              fuelType: station.fuel_type,
              gallons,
              note: t('refuel.navigatedNote'),
            })
          }}
          className="w-full"
        >
          <NavigationArrowIcon size={18} weight="fill" />
          {t('pick.navigate')}
        </LinkButton>
        <button
          type="button"
          onClick={async () => {
            await recordStationRefuel(station, {
              fuelType: station.fuel_type,
              gallons,
            })
            setRecorded(true)
            setTimeout(() => setRecorded(false), 3000)
          }}
          className="inline-flex min-h-11 w-full items-center justify-center gap-2 rounded-control border border-line bg-accent-soft px-4 py-2.5 text-[14px] font-medium text-ink transition hover:bg-opacity-90 active:scale-[0.98]"
        >
          <CheckCircleIcon size={16} weight={recorded ? 'fill' : 'regular'} className={recorded ? 'text-accent' : 'text-muted'} />
          <span>{recorded ? t('station.recorded') : t('station.recordFuel')}</span>
        </button>
      </div>
      </div>
      <div className="px-5 pb-4 pt-3">
      {row ? <RegionalPrice row={row}/> : null}

      {row?.price_comparison && ['cash','credit'].every(payment=>row.price_comparison!.evidence.some(e=>e.payment_type===payment && e.source===station.source && e.price_updated_at && Date.now()-new Date(e.price_updated_at).getTime()<=24*60*60*1000)) ? <div className="mt-2 flex flex-wrap gap-2 text-xs text-muted">{(['cash','credit'] as const).map(payment => {
        const quote = row.price_comparison?.evidence.filter(e => e.payment_type === payment && e.source === station.source && e.price_updated_at && Date.now()-new Date(e.price_updated_at).getTime() <= 24*60*60*1000).sort((a,b)=>new Date(b.price_updated_at!).getTime()-new Date(a.price_updated_at!).getTime())[0]
        return quote ? <span key={payment} className="rounded-full border border-line px-2 py-0.5">{t(payment === 'cash'?'prefs.cash':'prefs.card')} {perGallon(quote.price_per_gallon)}</span> : null
      })}</div> : null}

      {pick.recommendation.top_tier_preferred_over && station.top_tier_brand ? (
        <p className="mt-3 flex items-center gap-2 rounded-control bg-accent-soft px-3 py-2 text-[13px] text-accent">
          <TopTierBadge brand={station.top_tier_brand} />
          <span>{t('topTier.preferred', {
            amount: usd(pick.recommendation.top_tier_preferred_over.extra_cost),
            name: pick.recommendation.top_tier_preferred_over.station_name,
            margin: usd(pick.recommendation.top_tier_preferred_over.margin),
          })}</span>
        </p>
      ) : null}

      <div className="mt-2 grid grid-cols-2 items-start gap-2"><button type="button" className="w-full rounded-control py-2 text-sm font-medium text-ink hover:bg-sunken" onClick={() => setDetailsOpen(true)}>{t('station.view')}</button>
      <StationDetails station={station} row={row} open={detailsOpen} onClose={() => setDetailsOpen(false)} navApp={navApp} tripMode={tripMode} />
      {row ? (
        <div className="contents">
          <button
            type="button"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
            className="flex w-full items-center justify-center gap-1 rounded-control py-2 text-[14px] text-muted hover:text-ink"
          >
            {t('pick.why')}
            <CaretDownIcon size={14} className={`transition ${open ? 'rotate-180' : ''}`} />
          </button>
          {open ? (
            <div className="col-span-2 mt-2 rounded-control bg-sunken px-4 py-3"><CostEquation row={row} tripMode={tripMode}/>{pick.keys[0] === 'best_value' ? <p className="mt-2 text-xs text-muted">{t('pick.estimatedWithTime')} <span className="num">{usd(row.price_comparison?.comparable_cost_max ?? row.generalized_trip_cost)}</span></p> : null}<p className="mt-1 text-xs text-faint">{t('pick.comparisonNote')}</p>{trade ? <p className="mt-2 text-xs text-muted">{t('compare.rate', {rate:usd(trade.perHour)})}</p> : null}      {pick.keys.length > 1 ? (
        <p className="mt-2 flex flex-wrap gap-1.5">
          {pick.keys.slice(1).map((key) => (
            <span key={key} className="rounded-full bg-sunken px-2.5 py-0.5 text-[12px] text-muted">
              {t(`pick.also.${key}`)}
            </span>
          ))}
        </p>
      ) : null}
              <Breakdown row={row} rows={rows} gallons={gallons} />
            </div>
          ) : null}
        </div>
      ) : null}
      </div>
      </div>
    </section>
  )
}

export function AlternativePick({ pick, navApp, tripMode = 'round_trip' }: { pick: Pick; navApp: NavApp; tripMode?: 'round_trip' | 'on_route' }) {
  const { t } = useI18n()
  const [detailsOpen, setDetailsOpen] = useState(false)
  const { station, recommendation } = pick
  const Icon = ICON[pick.keys[0]]
  return (
    <li className="flex items-center gap-3 py-3">
      <span className="grid size-9 shrink-0 place-items-center rounded-control bg-sunken text-muted">
        <Icon size={18} weight="fill" />
      </span>
      <div className="min-w-0 flex-1">
        <p className="text-[12px] font-medium text-muted">{pick.keys.map((key) => t(`pick.${key}`)).join(' / ')}</p>
        <div className="flex items-center gap-1.5"><button type="button" onClick={() => setDetailsOpen(true)} className="min-w-0 truncate text-left text-[15px] font-medium underline decoration-line underline-offset-4" aria-label={`${t('station.view')} ${station.name}`}>{station.name}</button>{station.top_tier_brand ? <TopTierBadge brand={station.top_tier_brand} /> : null}</div>
        <StationRating station={station} />
        {pick.row?.route.source === "straight_line_estimate" ? <p className="text-xs text-caution">{t("coverage.estimated_route")}</p> : null}
        <p className="text-xs text-muted">{t(station.payment_type === 'cash' ? 'prefs.cash' : station.payment_type === 'credit' ? 'prefs.card' : 'station.unknownPayment')}</p>
      </div>
      <div className="text-right">
        <p className="num text-[15px] font-medium">{perGallon(comparisonPrice(station))}</p>
        <p className="num text-[12px] text-muted">{minutes(recommendation.extra_travel_minutes, t)}</p>
      </div>
      <a
        href={navigationUrl(navApp, station.location.lat, station.location.lng)}
        target="_blank"
        rel="noreferrer"
        onClick={() => {
          void recordStationRefuel(station, {
            fuelType: station.fuel_type,
            note: t('refuel.navigatedNote'),
          })
        }}
        aria-label={t('pick.navigateTo', { name: station.name })}
        className="grid size-10 shrink-0 place-items-center rounded-control border border-line text-ink hover:bg-sunken"
      >
        <NavigationArrowIcon size={17} />
      </a>
      <StationDetails station={station} row={pick.row} open={detailsOpen} onClose={() => setDetailsOpen(false)} navApp={navApp} tripMode={tripMode} />
    </li>
  )
}
