import { expect, it } from 'vitest'
import { constrainedConnection } from './network'

it('limits optional transfers on slow, high-latency and data-saving connections', () => {
  for (const connection of [{ saveData: true }, { effectiveType: '3g' }, { downlink: 0.8 }, { rtt: 800 }]) {
    expect(constrainedConnection(connection)).toBe(true)
  }
  expect(constrainedConnection({ effectiveType: '4g', downlink: 10, rtt: 40 })).toBe(false)
  expect(constrainedConnection(undefined)).toBe(false)
})
