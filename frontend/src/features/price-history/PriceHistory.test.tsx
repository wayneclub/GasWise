import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import type { PriceHistory as HistoryData } from '../../shared/api'
import { api } from '../../shared/api/client'
import { registerCatalog, type Locale, type MessageKey } from '../../shared/ui/i18n'
import { en } from '../../shared/ui/i18n/en'
import { es } from '../../shared/ui/i18n/es'
import { ja } from '../../shared/ui/i18n/ja'
import { ko } from '../../shared/ui/i18n/ko'
import { zhCN } from '../../shared/ui/i18n/zh-CN'
import { zhTW } from '../../shared/ui/i18n/zh-TW'
import { I18nProvider } from '../../shared/ui/i18n/I18nProvider'
import { PriceHistory } from './PriceHistory'
const station = { id: 'one', source: 'waze', name: 'Test', location: { lat: 34, lng: -118 }, fuel_type: 'regular' as const }
const observation = { observation_kind: 'report' as const, source: 'waze', station_id: 'one', payment_type: 'cash', condition: 'normal', price: '4.199', reported_at: '2026-10-12T12:00:00Z', observed_at: '2026-10-12T12:01:00Z', membership: null, octane: null }
afterEach(() => vi.restoreAllMocks())
const show = () => render(<I18nProvider locale="en"><PriceHistory station={station} /></I18nProvider>)
it('loads only on expansion and keeps payment and membership series separate', async () => {
  const fetch = vi.spyOn(api, 'priceHistory').mockResolvedValue({ truncated: false, observations: [observation, { ...observation, price: '4.099', reported_at: '2026-10-10T12:00:00Z' }, { ...observation, payment_type: 'credit', price: '4.999' }, { ...observation, condition: 'member', membership: 'Club', price: '3.999' }] })
  show()
  expect(fetch).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: /Price history/ }))
  fireEvent.click(await screen.findByRole('button', { name: /^Source \/ payment \/ conditions/ }))
  expect(screen.getAllByRole('option')).toHaveLength(3)
  expect(screen.getByText('+$0.10')).toBeInTheDocument()
  expect(screen.queryByText('$4.999')).not.toBeInTheDocument()
  fireEvent.click(screen.getAllByRole('option')[1])
  expect(screen.getByText(/One observation only/)).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: '7 days' }))
  await waitFor(() => expect(fetch).toHaveBeenLastCalledWith(expect.objectContaining({ days: 7 }), expect.any(AbortSignal)))
})
it('distinguishes missing history from a failed request and allows retry', async () => {
  vi.spyOn(api, 'priceHistory').mockRejectedValueOnce(new Error('offline')).mockResolvedValue({ observations: [], truncated: false })
  show(); fireEvent.click(screen.getByRole('button', { name: /Price history/ }))
  await screen.findByText('History is temporarily unavailable.')
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }))
  expect(await screen.findByText(/No observations in this period yet/)).toBeInTheDocument()
})
it('plots real daily checks separately while retaining the original source report time', async () => {
  vi.spyOn(api, 'priceHistory').mockResolvedValue({ truncated: false, observations: [
    { ...observation, observation_kind: 'daily_check', observed_at: '2026-10-13T12:00:00Z' },
    { ...observation, observation_kind: 'daily_check', observed_at: '2026-10-15T12:00:00Z' },
  ] })
  show(); fireEvent.click(screen.getByRole('button', { name: /Price history/ }))
  const chart = await screen.findByRole('img', { name: 'Recorded price observations over time' })
  const circles = chart.querySelectorAll('circle')
  expect(circles).toHaveLength(2)
  expect(circles[0].getAttribute('cx')).not.toBe(circles[1].getAttribute('cx'))
  expect(screen.getByText('View 2 observations')).toBeInTheDocument()
  expect(screen.getAllByText(/Source reported:/)).toHaveLength(2)
  expect(screen.getByText('$0.00')).toBeInTheDocument()
})

type Analysis = NonNullable<HistoryData['analysis']>
const CATALOGS = { en, 'zh-TW': zhTW, 'zh-CN': zhCN, es, ja, ko }
const HAN = /\p{Script=Han}/u
// Backend prose is deliberately Chinese here: the panel must never render it.
const analysis = (band: Partial<Analysis['price_band']> = {}, weekend: Partial<Analysis['weekend_cycle']> = {}): Analysis => ({
  observation_count: 1,
  price_band: { band: 'mid_range', percentile: 50, is_cycle_low: false, is_cycle_high: false, advice: '後端建議', ...band },
  weekend_cycle: { day_of_week: 'Monday', is_pre_weekend: false, pre_weekend_hike_risk: false, risk_level: 'low', trend: 'stable', message: '後端訊息', ...weekend },
})
const showAnalysis = async (locale: Locale, value: Analysis) => {
  registerCatalog(locale, CATALOGS[locale])
  vi.spyOn(api, 'priceHistory').mockResolvedValue({ truncated: false, observations: [observation], analysis: value })
  const { container } = render(<I18nProvider locale={locale}><PriceHistory station={station} /></I18nProvider>)
  fireEvent.click(screen.getByRole('button', { expanded: false }))
  await screen.findByText(CATALOGS[locale]['history.single'])
  expect(container).not.toHaveTextContent(/後端/)
  return container
}

it.each([
  ['en', { band: 'near_low', percentile: 12.5 }, 'Near recent low', '(percentile 13)', 'Prices are near their recent low. This is a good time to fill up.'],
  ['en', { band: 'mid_range', percentile: 50 }, 'Typical range', '(percentile 50)', 'Prices are in their usual range. Fill up as you normally would.'],
  ['en', { band: 'near_high', percentile: 90 }, 'Near recent high', '(percentile 90)', 'Prices are near their recent high. If you can wait, consider adding only half a tank for now.'],
  ['zh-TW', { band: 'near_low', percentile: 12.5 }, '近期低位', '（第 13 百分位）', '油價處於近期低位，建議把握時機加滿。'],
  ['zh-TW', { band: 'mid_range', percentile: 50 }, '常態區間', '（第 50 百分位）', '油價處於常態區間，可依平常習慣加油。'],
  ['zh-TW', { band: 'near_high', percentile: 90 }, '近期高位', '（第 90 百分位）', '油價處於近期高位，若不急著用車，建議先加半箱。'],
  ['zh-CN', { band: 'near_high', percentile: 90 }, '近期高位', '（第 90 百分位）', '油价处于近期高位，若不急着用车，建议先加半箱。'],
] as const)('explains the price band in %s: %o', async (locale, band, title, percentile, advice) => {
  await showAnalysis(locale, analysis(band))
  expect(screen.getByText(title)).toBeInTheDocument()
  expect(screen.getByText(percentile)).toBeInTheDocument()
  expect(screen.getByText(advice)).toBeInTheDocument()
  expect(screen.queryByText(CATALOGS[locale]['history.weekendTitle'])).not.toBeInTheDocument()
})

it.each([
  ['en', 'Not enough data yet. Fill up as you normally would.'],
  ['zh-TW', '資料不足，可依平常習慣加油。'],
] as const)('says when there is too little data for a percentile in %s', async (locale, advice) => {
  await showAnalysis(locale, analysis({ percentile: undefined }))
  expect(screen.getByText(advice)).toBeInTheDocument()
  expect(screen.queryByText(/percentile|百分位/)).not.toBeInTheDocument()
})

it.each([
  ['en', 'Thursday', 'rising', "It's Thursday and prices are rising, so an increase before the weekend is likely. Consider filling up today."],
  ['en', 'Friday', 'stable', "It's Friday, just before weekend demand peaks. Prices may go up, so consider filling up early."],
  ['zh-TW', 'Thursday', 'rising', '今天是星期四，油價正在上漲，週末前調漲的可能性高，建議今天加滿。'],
  ['zh-TW', 'Friday', 'stable', '今天是星期五，正值週末用油高峰前夕，油價可能調漲，建議提前加油。'],
  ['zh-CN', 'Friday', 'stable', '今天是星期五，正值周末用油高峰前夕，油价可能上涨，建议提前加油。'],
] as const)('explains the weekend risk in %s on %s when %s', async (locale, day_of_week, trend, message) => {
  await showAnalysis(locale, analysis({}, { day_of_week, trend, is_pre_weekend: true, pre_weekend_hike_risk: true, risk_level: trend === 'rising' ? 'high' : 'medium' }))
  expect(screen.getByText(CATALOGS[locale]['history.weekendTitle'])).toBeInTheDocument()
  expect(screen.getByText(message)).toBeInTheDocument()
})

it.each(['en', 'es', 'ko', 'ja'] as const)('shows no Chinese analysis text in %s', async (locale) => {
  for (const band of ['near_low', 'mid_range', 'near_high'] as const) for (const trend of ['rising', 'stable'] as const) {
    const container = await showAnalysis(locale, analysis({ band }, { day_of_week: 'Thursday', trend, pre_weekend_hike_risk: true }))
    // Japanese shares Han characters, so compare against the Chinese catalogs instead.
    if (locale !== 'ja') expect(container.textContent).not.toMatch(HAN)
    for (const [key, text] of Object.entries(CATALOGS[locale])) {
      if (!/^history\.(band|advice|weekend)/.test(key)) continue
      expect(text, key).not.toBe(zhTW[key as MessageKey])
      expect(text, key).not.toBe(zhCN[key as MessageKey])
    }
    cleanup()
  }
})

it('explains the selected payment series, not only the latest one', async () => {
  const { price_band, weekend_cycle } = analysis({ band: 'near_high', percentile: 90 })
  const cash = { ...observation, reported_at: '2026-10-11T12:00:00Z', payment_type: 'cash' }
  const credit = { ...observation, payment_type: 'credit' }
  const identity = { source: 'waze', station_id: 'one', condition: 'normal', observation_count: 1, weekend_cycle }
  vi.spyOn(api, 'priceHistory').mockResolvedValue({
    truncated: false, observations: [credit, cash], analysis: { price_band, weekend_cycle, observation_count: 2 },
    series: [
      { ...identity, payment_type: 'credit', price_band },
      { ...identity, payment_type: 'cash', price_band: { ...price_band, band: 'near_low', percentile: 10 } },
    ],
  })
  show(); fireEvent.click(screen.getByRole('button', { name: /Price history/ }))
  expect(await screen.findByText('Near recent high')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: /^Source \/ payment \/ conditions/ }))
  fireEvent.click(screen.getAllByRole('option')[1])
  expect(screen.getByText('Near recent low')).toBeInTheDocument()
  expect(screen.queryByText('Near recent high')).not.toBeInTheDocument()
})
