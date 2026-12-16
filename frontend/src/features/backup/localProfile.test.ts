/// <reference types="node" />
import { webcrypto } from 'node:crypto'
import { IDBFactory } from 'fake-indexeddb'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { DEFAULT_PREFS } from '../../entities/profile/prefs'
import { exportPrivateBackup, getLocalProfile, importPrivateBackup, resetLocalProfile, shortProfileId } from './localProfile'
import type { VehicleIdentity } from '../../entities/vehicle/identityTypes'
import { recordRefuel, saveFuelAssistantSettings } from '../../entities/refuel/fuelAssistant'
import { saveFavorite } from '../../entities/favorites/favorites'

const identity: VehicleIdentity = { kind: 'vin', value: { vin: 'A'.repeat(17) } }
const first = '11111111-1111-4111-8111-111111111111'
const second = '22222222-2222-4222-8222-222222222222'

beforeEach(() => {
  vi.stubGlobal('indexedDB', new IDBFactory())
  let next = first
  vi.stubGlobal('crypto', {
    subtle: webcrypto.subtle,
    getRandomValues: webcrypto.getRandomValues.bind(webcrypto),
    randomUUID: () => { const value = next; next = second; return value },
  })
})
afterEach(() => vi.unstubAllGlobals())

it('creates one browser-local profile and rotates it only when cleared', async () => {
  expect(await getLocalProfile()).toMatchObject({ id: first })
  expect(await getLocalProfile()).toMatchObject({ id: first })
  expect(shortProfileId(await resetLocalProfile())).toBe('22222222')
})

it('encrypts a complete private backup and restores it only with the password', async () => {
  await getLocalProfile()
  await saveFuelAssistantSettings({ weeklyMiles: 321, typicalGallons: 11 })
  await recordRefuel(new Date('2026-10-20T08:00:00Z'))
  await saveFavorite({
    id: 'test:fav_1',
    stationId: 'fav_1',
    name: 'Backup Shell',
    location: { lat: 34, lng: -118 },
    addedAt: '2026-10-20T09:00:00Z',
  })
  const backup = await exportPrivateBackup({ ...DEFAULT_PREFS, gallons: 17 }, identity, 'correct horse')
  expect(backup).not.toContain(identity.value.vin)
  expect(backup).not.toContain('"gallons":17')
  await expect(importPrivateBackup(backup, 'wrong password')).rejects.toThrow('invalid_backup')
  const restored = await importPrivateBackup(backup, 'correct horse')
  expect(restored.identity).toEqual(identity)
  expect(restored.prefs.gallons).toBe(17)
  expect(restored.profile.id).toBe(first)
  expect(restored.assistant?.settings.weeklyMiles).toBe(321)
  expect(restored.assistant?.events[0].at).toBe('2026-10-20T08:00:00.000Z')
  expect(restored.favorites?.[0].name).toBe('Backup Shell')
})

it('rejects short backup passwords and malformed files', async () => {
  await expect(exportPrivateBackup(DEFAULT_PREFS, null, 'short')).rejects.toThrow('weak_passphrase')
  await expect(importPrivateBackup('{}', 'long enough')).rejects.toThrow('invalid_backup')
})

it('rejects malformed algorithm and work-factor metadata before deriving a key', async () => {
  const derive = vi.spyOn(webcrypto.subtle, 'deriveKey')
  try {
    const envelope = { format: 'gaswise-private-backup', version: 1,
      cipher: { name: 'AES-GCM', iv: btoa('0'.repeat(12)) }, ciphertext: btoa('0'.repeat(16)),
      kdf: { name: 'PBKDF2', hash: 'SHA-256', iterations: 310000, salt: btoa('0'.repeat(16)) } }
    for (const change of [{ name: 'other' }, { hash: 'SHA-1' }, { iterations: 99999 }, { iterations: 2000001 }, { iterations: 100000.5 }]) {
      const value = JSON.stringify({ ...envelope, kdf: { ...envelope.kdf, ...change } })
      await expect(importPrivateBackup(value, 'correct horse')).rejects.toThrow('invalid_backup')
    }
    expect(derive).not.toHaveBeenCalled()
  } finally { derive.mockRestore() }
})
