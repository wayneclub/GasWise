import type { RefuelEvent, FuelAssistantSettings, NeedEstimate } from '../../entities/refuel'
import { alertCredential } from '../../entities/alerts'
import { api } from '../../shared/api'

function median(values: number[]): number {
  const sorted = [...values].sort((a, b) => a - b)
  const middle = Math.floor(sorted.length / 2)
  return sorted.length % 2 ? sorted[middle] : (sorted[middle - 1] + sorted[middle]) / 2
}

export function estimateNeed(events: RefuelEvent[], settings: FuelAssistantSettings, mpg: number,
                             now = new Date(),
                             mpgBasis: 'epa_vehicle' | 'manual_mpg' = 'manual_mpg'): NeedEstimate {
  const valid = events.map(event => Date.parse(event.at)).filter(Number.isFinite).sort((a, b) => b - a)
  const canDerive = Number.isFinite(mpg) && mpg > 0 && settings.weeklyMiles > 0 && settings.typicalGallons > 0
  const unknown = (): NeedEstimate => ({ state: 'unknown', confidence: 'low', earliestDays: null, latestDays: null,
    basis: canDerive ? mpgBasis : 'insufficient_data', observations: valid.length })
  if (!valid.length) return unknown()
  const intervals = valid.slice(0, 6).flatMap((time, index, list) => {
    if (index === list.length - 1) return []
    const days = (time - list[index + 1]) / 86_400_000
    return days >= 2 && days <= 60 ? [days] : []
  })
  if (!intervals.length && !canDerive) return unknown()
  const cycle = intervals.length ? median(intervals) : settings.typicalGallons * mpg / settings.weeklyMiles * 7
  const confidence = intervals.length >= 3 ? 'high' : intervals.length >= 1 ? 'medium' : 'low'
  const elapsed = Math.max(0, (now.getTime() - valid[0]) / 86_400_000)
  const remaining = cycle - elapsed
  const uncertainty = cycle * (confidence === 'high' ? 0.15 : confidence === 'medium' ? 0.25 : 0.4)
  const progress = elapsed / Math.max(cycle, 1)
  return {
    state: progress >= 0.9 ? 'due' : progress >= 0.65 ? 'approaching' : 'not_due',
    confidence,
    earliestDays: Math.max(0, Math.round(remaining - uncertainty)),
    latestDays: Math.max(0, Math.round(remaining + uncertainty)),
    basis: intervals.length ? 'refuel_cadence' : mpgBasis,
    observations: valid.length,
  }
}

export async function syncNeedEstimate(estimate: NeedEstimate): Promise<void> {
  const credential = await alertCredential()
  if (!credential) return
  await api.updateAlertNeed({ ...credential, state: estimate.state, confidence: estimate.confidence, ttl_hours: 48 })
}
