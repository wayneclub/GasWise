import { expect, it } from 'vitest'
import { vehicleMpg } from '../entities/vehicle'

it('reports the source of mileage and never invents an unstated estimate', () => {
  expect(vehicleMpg({ combinedMpg: '33' }, '30')).toEqual({ value: 33, basis: 'verified' })
  expect(vehicleMpg(null, '30')).toEqual({ value: 30, basis: 'user' })
  expect(vehicleMpg(null, null, 25)).toEqual({ value: 25, basis: 'estimated' })
  expect(vehicleMpg(null, '0')).toEqual({ value: null, basis: 'unknown' })
})
