import { openDatabase } from '../../shared/storage'
import type { Origin } from '../../shared/browser'

const DATABASE = 'gaswise-lifezones-v1'
const STORE = 'zones'

export interface LifeZone {
  id: string
  kind: 'home' | 'work' | 'custom'
  name: string
  query: string
  origin: Origin
  radiusMiles: number
  lastObservedPrice?: number
  updatedAt: string
}

export interface ArbitrageOpportunity {
  fromZone: LifeZone
  toZone: LifeZone
  priceDiff: number // $/gal (e.g. 0.45)
  detourMiles: number
  grossSavings: number
  detourCost: number
  netSavings: number
  isBeneficial: boolean
}

function openDB(): Promise<IDBDatabase> {
  return openDatabase(DATABASE, 1, [{ name: STORE, since: 1, keyPath: 'id' }], 'lifezones_storage_unavailable')
}

async function transact<T>(mode: IDBTransactionMode, run: (store: IDBObjectStore) => IDBRequest<T>): Promise<T> {
  const db = await openDB()
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE, mode)
      const store = tx.objectStore(STORE)
      const req = run(store)
      req.onsuccess = () => resolve(req.result)
      req.onerror = tx.onerror = tx.onabort = () => reject(new Error('lifezones_storage_unavailable'))
    })
  } finally {
    db.close()
  }
}

export async function loadLifeZones(): Promise<LifeZone[]> {
  try {
    const list = await transact<LifeZone[]>('readonly', store => store.getAll())
    return (list ?? []).sort((a, b) => {
      const order = { home: 0, work: 1, custom: 2 }
      return (order[a.kind] ?? 2) - (order[b.kind] ?? 2)
    })
  } catch {
    return []
  }
}

export async function saveLifeZone(zone: LifeZone): Promise<void> {
  await transact('readwrite', store => store.put({ ...zone, updatedAt: new Date().toISOString() }))
}

export async function deleteLifeZone(id: string): Promise<void> {
  await transact('readwrite', store => store.delete(id))
}

export async function clearLifeZones(): Promise<void> {
  await new Promise<void>((resolve, reject) => {
    const req = indexedDB.deleteDatabase(DATABASE)
    req.onsuccess = () => resolve()
    req.onerror = req.onblocked = () => reject(new Error('lifezones_storage_unavailable'))
  })
}

export async function replaceLifeZones(zones: LifeZone[]): Promise<void> {
  await clearLifeZones()
  for (const zone of zones.slice(0, 3)) {
    await saveLifeZone(zone)
  }
}

/**
 * Approximate distance between two coordinates in miles using Haversine formula.
 */
export function estimateDistanceMiles(a: Origin, b: Origin): number {
  const R = 3958.8 // Earth radius in miles
  const dLat = (b.lat - a.lat) * (Math.PI / 180)
  const dLng = (b.lng - a.lng) * (Math.PI / 180)
  const sinDLat = Math.sin(dLat / 2)
  const sinDLng = Math.sin(dLng / 2)
  const sq = sinDLat * sinDLat +
    Math.cos(a.lat * (Math.PI / 180)) * Math.cos(b.lat * (Math.PI / 180)) * sinDLng * sinDLng
  return 2 * R * Math.asin(Math.min(1, Math.sqrt(sq)))
}

/**
 * Calculates whether refueling at a neighboring Life Zone (e.g. Work 90007 vs Home 90015)
 * provides a positive net savings after factoring in the detour driving cost.
 */
export function calculateArbitrage(
  fromZone: LifeZone,
  toZone: LifeZone,
  gallons: number,
  mpg: number | null,
  overrideDetourMiles?: number
): ArbitrageOpportunity | null {
  if (!fromZone.lastObservedPrice || !toZone.lastObservedPrice) return null
  const priceDiff = fromZone.lastObservedPrice - toZone.lastObservedPrice
  if (priceDiff <= 0) return null

  const detourMiles = overrideDetourMiles ?? Math.round(estimateDistanceMiles(fromZone.origin, toZone.origin) * 10) / 10
  if (!mpg || mpg <= 0) return null
  const grossSavings = Math.round(priceDiff * gallons * 100) / 100
  const detourCost = Math.round(((detourMiles / mpg) * toZone.lastObservedPrice) * 100) / 100
  const netSavings = Math.round((grossSavings - detourCost) * 100) / 100

  return {
    fromZone,
    toZone,
    priceDiff: Math.round(priceDiff * 100) / 100,
    detourMiles,
    grossSavings,
    detourCost,
    netSavings,
    isBeneficial: netSavings >= 1.0,
  }
}
