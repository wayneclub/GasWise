import type { Station } from '../../api/types'

export type StationSummary = Pick<Station, 'name' | 'location'> & Partial<Station> & { discovery_state?: 'observed' | 'known'; last_seen_at?: string | null }
