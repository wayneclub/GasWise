import type { Station } from '../../shared/api'
import { alertCredential, alertWatchKey, isAlertWatched, updateAlertWatch } from '../../entities/alerts'

/**
 * Synchronizes aggregated watches for the life zones without transmitting any personal labels.
 * Only anonymous station IDs and fuel conditions are monitored on the server.
 */
export async function syncAggregatedLifeZoneWatches(
  stations: Station[],
  fuelType: Station['fuel_type'] = 'regular'
): Promise<number> {
  const creds = await alertCredential()
  if (!creds) return 0

  let watchedCount = 0
  const candidates = stations.slice(0, 5)
  for (const station of candidates) {
    if (!station.id || !station.source) continue
    const watch = {
      enabled: true,
      canonical_id: station.canonical_id ?? null,
      source: station.source,
      station_id: station.id,
      station_name: station.name ?? station.id,
      fuel_type: station.fuel_type ?? fuelType,
      payment_type: station.payment_type ?? ('unknown' as const),
      membership_required: station.membership_required ?? null,
      octane: station.octane ?? null,
      currency: 'USD' as const,
      unit: 'US_gallon' as const,
      expected_gallons: 10,
      threshold_cents: 10,
    }
    const key = alertWatchKey(watch)
    const already = await isAlertWatched(key)
    if (!already) {
      try {
        await updateAlertWatch(watch)
        watchedCount++
      } catch {}
    }
  }
  return watchedCount
}
