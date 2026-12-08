import { useCallback, useEffect, useState } from 'react'
import { api } from '../api/client'
import type { OfflineSearchPack, OfflineStation, SmartResult } from '../api/types'

const DATABASE = 'gaswise-offline-search-v1'
const STORE = 'packs'
const SLOT = 'latest'
const CHANGE = 'gaswise:offline-search-changed'

async function transaction(mode: IDBTransactionMode, value?: OfflineSearchPack | null): Promise<unknown> {
  if (typeof indexedDB === 'undefined') throw new Error('offline_storage_unavailable')
  const db = await new Promise<IDBDatabase>((resolve, reject) => {
    const request = indexedDB.open(DATABASE, 1)
    request.onupgradeneeded = () => request.result.createObjectStore(STORE)
    request.onsuccess = () => resolve(request.result)
    request.onerror = request.onblocked = () => reject(new Error('offline_storage_unavailable'))
  })
  return new Promise((resolve, reject) => {
    const tx = db.transaction(STORE, mode)
    const store = tx.objectStore(STORE)
    const request = mode === 'readonly' ? store.get(SLOT) : value ? store.put(value, SLOT) : store.delete(SLOT)
    let result: unknown
    request.onsuccess = () => { result = request.result }
    tx.oncomplete = () => { db.close(); resolve(result) }
    tx.onerror = tx.onabort = () => { db.close(); reject(new Error('offline_storage_unavailable')) }
  })
}

export async function readOfflinePack(): Promise<OfflineSearchPack | null> {
  try {
    const value = await transaction('readonly') as OfflineSearchPack | undefined
    if (!value || value.version !== 1 || !Array.isArray(value.stations) || value.stations.length > 250 || !value.index) return null
    if (Date.parse(value.expires_at) <= Date.now() || !Number.isFinite(Date.parse(value.expires_at))) {
      await transaction('readwrite', null)
      return null
    }
    return value
  } catch { return null }
}

export async function saveOfflinePack(pack: OfflineSearchPack) {
  await transaction('readwrite', pack)
  window.dispatchEvent(new Event(CHANGE))
}

export async function clearOfflinePack() {
  await transaction('readwrite', null)
  window.dispatchEvent(new Event(CHANGE))
}

/** Lookup only: intersect backend-built postings, preserving the backend's exact record order. */
export function lookupOfflineStations(pack: OfflineSearchPack, query: string): OfflineStation[] {
  const words = query.toLowerCase().normalize('NFKD').replace(/\p{M}/gu, '').match(/[\p{L}\p{N}]+/gu) ?? []
  if (!words.length) return []
  const matches = words.map(word => new Set(Object.hasOwn(pack.index, word) ? pack.index[word] : []))
  return pack.stations.filter(station => matches.every(keys => keys.has(station.key)))
}

export function useOfflineStations() {
  const [pack, setPack] = useState<OfflineSearchPack | null>(null)
  const [saving, setSaving] = useState(false)
  useEffect(() => {
    let live = true
    const refresh = () => { void readOfflinePack().then(value => { if (live) setPack(value) }) }
    refresh()
    window.addEventListener(CHANGE, refresh)
    return () => { live = false; window.removeEventListener(CHANGE, refresh) }
  }, [])
  useEffect(() => {
    if (!pack) return
    const timer = window.setTimeout(() => { setPack(null); void clearOfflinePack().catch(() => {}) }, Math.max(0, Date.parse(pack.expires_at) - Date.now()))
    return () => window.clearTimeout(timer)
  }, [pack])
  const download = useCallback(async (result: SmartResult) => {
    setSaving(true)
    try {
      const next = await api.offlinePack(result.snapshot, result.signature)
      await saveOfflinePack(next)
      setPack(next)
    } finally { setSaving(false) }
  }, [])
  return { pack, saving, download, clear: clearOfflinePack }
}
