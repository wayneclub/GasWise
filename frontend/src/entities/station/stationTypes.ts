import type { Station } from '../../shared/api'

export type StationSummary = Pick<Station, 'name' | 'location'> & Partial<Station> & { discovery_state?: 'observed' | 'known'; last_seen_at?: string | null }
