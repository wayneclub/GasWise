import type { PlateRequest, VinRequest } from '../../shared/api'

export type VehicleIdentity = { kind: 'vin'; value: VinRequest } | { kind: 'plate'; value: PlateRequest }
