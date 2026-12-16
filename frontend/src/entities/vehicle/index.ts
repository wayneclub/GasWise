type Mpg = { value: number; basis: 'verified' | 'user' | 'estimated' } | { value: null; basis: 'unknown' }

export function vehicleMpg(vehicle: { combinedMpg: string } | null, manual: string | null, estimate?: number): Mpg {
  const verified = Number(vehicle?.combinedMpg)
  if (Number.isFinite(verified) && verified > 0) return { value: verified, basis: 'verified' }
  const user = Number(manual)
  if (Number.isFinite(user) && user > 0) return { value: user, basis: 'user' }
  if (estimate && Number.isFinite(estimate) && estimate > 0) return { value: estimate, basis: 'estimated' }
  return { value: null, basis: 'unknown' }
}
