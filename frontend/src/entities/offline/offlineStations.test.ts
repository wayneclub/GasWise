import { IDBFactory } from 'fake-indexeddb'
import { afterEach, expect, it, vi } from 'vitest'
import type { OfflineSearchPack } from '../../shared/api/types'
import { clearOfflinePack, lookupOfflineStations, readOfflinePack, saveOfflinePack } from './offlineStations'

const pack: OfflineSearchPack = {
  version: 1, generated_at: new Date().toISOString(), expires_at: new Date(Date.now() + 86400000).toISOString(), context_id: 'opaque-context',
  fuel_type: 'premium', gallons: '10', payment_type: 'credit', trip_mode: 'round_trip', strategy: 'best_value',
  stations: [
    { key: 'costco', name: 'Costco Gas Station', address: 'West Covina', location: { lat:34,lng:-118 }, total_cost: '60.00', extra_travel_minutes: '12', status: 'routed', estimated_route: false },
    { key: 'shell', name: 'Shell', address: 'West Covina', location: { lat:34,lng:-118 }, total_cost: '50.00', extra_travel_minutes: '4', status: 'routed', estimated_route: false },
  ],
  index: { west: ['costco','shell'], covina: ['costco','shell'], costco: ['costco'], cost: ['costco'], gas: ['costco','shell'], station: ['costco','shell'] },
}
afterEach(() => vi.unstubAllGlobals())

it('performs only index lookup and preserves the backend order even when totals differ', () => {
  expect(lookupOfflineStations(pack, 'west covina costco gas station').map(s=>s.key)).toEqual(['costco'])
  expect(lookupOfflineStations(pack, 'west covina').map(s=>s.key)).toEqual(['costco','shell'])
  expect(lookupOfflineStations(pack, 'unavailable city')).toEqual([])
})

it('keeps a downloaded pack across page reads and supports removal and expiry', async () => {
  vi.stubGlobal('indexedDB', new IDBFactory())
  await saveOfflinePack(pack)
  expect(await readOfflinePack()).toEqual(pack)
  await clearOfflinePack()
  expect(await readOfflinePack()).toBeNull()
  await saveOfflinePack({ ...pack, expires_at: new Date(Date.now() - 1).toISOString() })
  expect(await readOfflinePack()).toBeNull()
})
