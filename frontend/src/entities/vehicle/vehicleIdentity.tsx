import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import type { VehicleIdentity } from './identityTypes'
export type { VehicleIdentity } from './identityTypes'
import {
  loadIdentity,
  loadAllIdentities,
  saveIdentity,
  saveVehicleIdentity,
  supportsIdentityVault,
} from './identityVault'
import { requestPersistentStorage } from '../../shared/storage'


export interface VehicleIdentityContextValue {
  identity: VehicleIdentity | null
  setIdentity: (identity: VehicleIdentity | null) => void
  getVehicleIdentity: (vehicleId?: number | null) => VehicleIdentity | null
  setVehicleIdentity: (vehicleId: number, identity: VehicleIdentity | null) => void
  identities: Record<number, VehicleIdentity>
  replaceIdentities?: (map: Record<number, VehicleIdentity>, legacy: VehicleIdentity | null) => void
  storageStatus?: 'encrypted' | 'session'
  storageError?: boolean
  ready?: boolean
}

export const VehicleIdentityContext = createContext<VehicleIdentityContextValue>({
  identity: null,
  setIdentity: () => {},
  getVehicleIdentity: () => null,
  setVehicleIdentity: () => {},
  identities: {},
})

export const useVehicleIdentity = () => useContext(VehicleIdentityContext)

export function useEncryptedVehicleIdentity(activeVehicleId?: number | null) {
  const [identities, setIdentities] = useState<Record<number, VehicleIdentity>>({})
  const [legacyIdentity, setLegacyIdentity] = useState<VehicleIdentity | null>(null)
  const [ready, setReady] = useState(!supportsIdentityVault())
  const [storageStatus, setStorageStatus] = useState<'encrypted' | 'session'>('session')
  const [storageError, setStorageError] = useState(false)

  // Load encrypted vault on mount
  useEffect(() => {
    if (!supportsIdentityVault()) return
    let active = true
    Promise.all([loadIdentity(), loadAllIdentities()])
      .then(([single, map]) => {
        if (!active) return
        const id = single?.value.vehicle_id
        if (id != null && single) map[id] ??= single
        setLegacyIdentity(id == null ? single : null)
        setIdentities(map)
        setStorageStatus('encrypted')
        setReady(true)
      })
      .catch(() => {
        if (active) {
          setReady(true)
          setStorageError(true)
        }
      })
    return () => {
      active = false
    }
  }, [])

  // Unassigned legacy data is only visible when no vehicle is selected.
  const currentIdentity = activeVehicleId == null ? legacyIdentity : identities[activeVehicleId] ?? null

  // Get identity for a specific vehicleId
  const getVehicleIdentity = useCallback(
    (vehicleId?: number | null): VehicleIdentity | null => {
      if (typeof vehicleId === 'number') {
        return identities[vehicleId] ?? null
      }
      return currentIdentity
    },
    [identities, currentIdentity],
  )

  // Set identity for a specific vehicleId
  const setVehicleIdentity = useCallback(
    (vehicleId: number, value: VehicleIdentity | null) => {
      setIdentities((prev) => {
        const next = { ...prev }
        if (value) next[vehicleId] = value
        else delete next[vehicleId]
        return next
      })


      if (!supportsIdentityVault()) return
      void saveVehicleIdentity(vehicleId, value)
        .then(() => {
          setStorageStatus('encrypted')
          setStorageError(false)
          if (value) void requestPersistentStorage()
        })
        .catch(() => {
          setStorageStatus('session')
          setStorageError(true)
        })
    },
    [],
  )

  const setIdentity = useCallback(
    (value: VehicleIdentity | null) => {
      const target = value?.value.vehicle_id ?? activeVehicleId
      if (target != null) return setVehicleIdentity(target, value)
      setLegacyIdentity(value)
      if (supportsIdentityVault()) void saveIdentity(value).then(() => {
        setStorageStatus('encrypted')
        setStorageError(false)
        if (value) void requestPersistentStorage()
      }).catch(() => {
        setStorageStatus('session')
        setStorageError(true)
      })
    },
    [activeVehicleId, setVehicleIdentity],
  )

  return {
    identity: currentIdentity,
    replaceIdentities(map: Record<number, VehicleIdentity>, legacy: VehicleIdentity | null) {
      setIdentities(map)
      setLegacyIdentity(legacy)
    },
    setIdentity,
    getVehicleIdentity,
    setVehicleIdentity,
    identities,
    storageStatus,
    storageError,
    ready,
  }
}
