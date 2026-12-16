import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import type { SmartResult } from '../../shared/api/types'
import fixture from '../../test/fixtures/demo-search.json'
import { SearchFallback } from './SearchFallback'

function emptyResult() {
  const result = structuredClone(fixture) as unknown as SmartResult
  result.snapshot.stations = []
  result.snapshot.inventory = []
  result.ranking!.results = []
  result.snapshot.source_statuses = [{ source: 'google_maps_web', status: 'ok', quote_count: 0 }]
  return result
}

it('distinguishes a completed empty search and offers explicit radius choices', () => {
  const onRadius = vi.fn()
  render(<SearchFallback result={emptyResult()} completing={false} radius={5} navApp="google" onRadius={onRadius} onRetry={vi.fn()} />)
  expect(screen.getByText('No eligible live fuel prices nearby')).toBeInTheDocument()
  fireEvent.click(screen.getByRole('button', { name: 'Expand to 10 miles' }))
  fireEvent.click(screen.getByRole('button', { name: 'Expand to 20 miles' }))
  expect(onRadius.mock.calls).toEqual([[10], [20]])
  expect(screen.queryByRole('link', { name: 'Navigate' })).not.toBeInTheDocument()
})

it('shows real unpriced inventory with navigation without inventing a price', () => {
  const result = emptyResult()
  result.snapshot.inventory = [{ discovery_state: 'observed', place_id: 'rural-1', name: 'Small Town Fuel', address: '1 Main St', location: { lat: 34, lng: -118 }, available_fuel_types: [], distance_meters: 0 }]
  render(<SearchFallback result={result} completing={false} radius={10} navApp="google" onRadius={vi.fn()} onRetry={vi.fn()} />)
  expect(screen.getByText('Small Town Fuel')).toBeInTheDocument()
  expect(screen.getByText('Price not reported')).toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Navigate' })).toHaveAttribute('href', expect.stringContaining('destination=34,-118'))
  expect(screen.queryByRole('button', { name: 'Expand to 10 miles' })).not.toBeInTheDocument()
})

it('labels old source prices and source failures independently', () => {
  const result = emptyResult()
  const station = structuredClone((fixture as unknown as SmartResult).snapshot.stations[0])
  station.price_updated_at = '2020-01-01T00:00:00Z'
  result.snapshot.stations = [station]
  result.snapshot.source_statuses = [{ source: 'waze', status: 'unavailable', detail: 'timeout', quote_count: 0 }]
  render(<SearchFallback result={result} completing={false} radius={20} navApp="google" onRadius={vi.fn()} onRetry={vi.fn()} />)
  expect(screen.getByText(/Expired report/)).toBeInTheDocument()
  expect(screen.getByText('Some price sources could not be reached')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
})

it('keeps partial empty data in a completing state until all sources settle', () => {
  render(<SearchFallback result={emptyResult()} completing radius={5} navApp="google" onRadius={vi.fn()} onRetry={vi.fn()} />)
  expect(screen.getByText('Filling in live fuel prices')).toBeInTheDocument()
  expect(screen.queryByText('No eligible live fuel prices nearby')).not.toBeInTheDocument()
})

it('keeps long station identities intact and navigation beside the data, with a secondary touch target', () => {
  const result = emptyResult()
  const name = 'Olancha Mobil Mart 1 — Highway Service Station'
  const address = '601 US-395, Olancha, California 93549'
  result.snapshot.inventory = [{ discovery_state: 'observed', place_id: 'olancha', name, address, location: { lat: 36, lng: -118 }, available_fuel_types: [], distance_meters: 0 }]
  render(<SearchFallback result={result} completing={false} radius={20} navApp="google" onRadius={vi.fn()} onRetry={vi.fn()} />)
  const article = screen.getByRole('article')
  expect(screen.getByRole('heading', { name })).toHaveClass('break-words')
  expect(screen.getByText(address)).toHaveClass('break-words')
  expect(article).toHaveClass('grid-cols-[minmax(0,1fr)_auto]')
  expect(screen.getByRole('link', { name: 'Navigate' })).toHaveClass('min-h-11', 'border')
  expect(screen.getByRole('link', { name: 'Navigate' })).not.toHaveClass('bg-ink')
  expect(screen.getByText('Price not reported')).toBeInTheDocument()
})

it('makes clear that a Waze failure leaves other source prices available', () => {
  const result = emptyResult()
  result.snapshot.source_statuses = [
    { source: 'waze', status: 'unavailable', quote_count: 0, detail: 'waze_reauthentication_required' },
    { source: 'gasbuddy_web', status: 'ok', quote_count: 3 },
  ]
  render(<SearchFallback result={result} completing={false} radius={5} navApp="google" onRadius={vi.fn()} onRetry={vi.fn()} />)
  expect(screen.getByText('Prices from GasBuddy are still available; unavailable sources are omitted.')).toBeInTheDocument()
  expect(screen.getByText('Waze: temporarily unavailable')).toBeInTheDocument()
})

it('labels retained catalog stations without claiming a current price or observation', () => {
  const result = emptyResult()
  result.snapshot.inventory = [{ place_id: 'known', name: 'Previously Found Station',
    location: { lat: 34, lng: -118 }, distance_meters: 0, available_fuel_types: [],
    discovery_state: 'known', last_seen_at: '2026-10-20T12:00:00Z' }]
  render(<SearchFallback result={result} completing={false} radius={5} navApp="google" onRadius={vi.fn()} onRetry={vi.fn()} />)
  expect(screen.getByText(/not rediscovered in this search/)).toBeInTheDocument()
  expect(screen.getByText('Price not reported')).toBeInTheDocument()
})
