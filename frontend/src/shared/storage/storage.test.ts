import { IDBFactory } from 'fake-indexeddb'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { openDatabase, reloadStorage } from './index'
import { loadFuelAssistant } from '../../entities/refuel/fuelAssistant'
import { loadLifeZones } from '../../entities/life-zones/lifeZones'
import { loadFavorites } from '../../entities/favorites/favorites'
import { readOfflinePack } from '../../entities/offline/offlineStations'
import { getLocalProfile } from '../../features/backup/localProfile'
import { isAlertWatched } from '../../entities/alerts/smartAlerts'

beforeEach(() => vi.stubGlobal('indexedDB', new IDBFactory()))
afterEach(() => vi.unstubAllGlobals())

function seed(name: string, rows: [string, unknown, string?][]) {
  return new Promise<void>((resolve, reject) => {
    const request = indexedDB.open('gaswise-' + name + '-v1', 1)
    request.onupgradeneeded = () => {
      for (const [store, data, key] of rows) {
        const table = request.result.createObjectStore(store, key ? undefined : { keyPath: 'id' })
        if (key) table.put(data, key)
        else table.put(data)
      }
    }
    request.onsuccess = () => { request.result.close(); resolve() }
    request.onerror = () => reject(request.error)
  })
}

it('reads the original object stores and upgrades alerts without losing credentials', async () => {
  const at = '2026-10-20T08:00:00.000Z'
  const location = { lat: 34, lng: -118 }
  const favorite = { id: 'a', name: 'Fuel', stationId: 'a', location, addedAt: at }
  const home = { id: 'b', kind: 'home', name: 'Home', origin: location, updatedAt: at }
  const event = { id: 'c', at }
  const settings = { typicalGallons: 9, weeklyMiles: 100 }
  const profile = { id: '11111111-1111-4111-8111-111111111111', createdAt: at }
  const pack = { version: 1, expires_at: '2099-01-01T00:00:00Z', stations: [], index: {} }
  const auth = { installation_id: 'fixture', installation_token: 'test' }
  await Promise.all([
    seed('favorites', [['favorites', favorite]]),
    seed('lifezones', [['zones', home]]),
    seed('fuel-assistant', [['refuels', event], ['settings', settings, 'current']]),
    seed('profile', [['profile', profile, 'current']]),
    seed('offline-search', [['packs', pack, 'latest']]),
    seed('alerts', [['credentials', auth, 'current']]),
  ])
  expect(await loadFavorites()).toEqual([favorite])
  expect(await loadLifeZones()).toEqual([home])
  expect(await loadFuelAssistant()).toEqual({ events: [event], settings })
  expect(await getLocalProfile()).toEqual(profile)
  expect(await readOfflinePack()).toEqual(pack)
  expect(await isAlertWatched('test')).toBe(false)
  const db = await openDatabase('gaswise-alerts-v1', 2, [], 'error')
  const read = db.transaction('credentials').objectStore('credentials').get('current')
  await new Promise<void>(resolve => { read.onsuccess = () => resolve() })
  expect(read.result).toEqual(auth)
  db.close()
})

it('closes on version change and prompts the user to reload', async () => {
  const notice = vi.fn()
  window.addEventListener(reloadStorage, notice, { once: true })
  const db = await openDatabase('fixture', 1, [{ name: 'items', since: 1 }], 'error')
  const next = await openDatabase('fixture', 2, [{ name: 'items', since: 2 }], 'error')
  expect(notice).toHaveBeenCalledOnce()
  expect(() => db.transaction('items')).toThrow()
  next.close()
})
