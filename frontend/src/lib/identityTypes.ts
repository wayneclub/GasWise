import type { PlateRequest, VinRequest } from '../api/types'

export type VehicleIdentity = { kind: 'vin'; value: VinRequest } | { kind: 'plate'; value: PlateRequest }
