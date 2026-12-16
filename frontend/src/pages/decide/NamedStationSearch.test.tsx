import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { api } from '../../shared/api/client'
import type { SmartResult } from '../../shared/api/types'
import { I18nProvider } from '../../shared/ui/i18n/I18nProvider'
import fixture from '../../test/fixtures/demo-search.json'
import { NamedStationSearch } from './NamedStationSearch'

const candidate = { place_id: 'west-covina', name: 'Costco Gasoline', address: 'West Covina, CA', location: { lat: 34.07, lng: -117.93 }, available_fuel_types: ['premium'], distance_meters: 12000, discovery_state: 'observed' as const }

it('searches outside the current results and adds the chosen station to the held comparison', async () => {
  const search = vi.spyOn(api, 'searchStations').mockResolvedValue({ candidates: [candidate] })
  const add = vi.fn().mockResolvedValue(undefined)
  const result = structuredClone(fixture) as unknown as SmartResult
  render(<I18nProvider locale="en"><NamedStationSearch result={result} disabled={false} onAdd={add} /></I18nProvider>)
  fireEvent.change(screen.getByRole('searchbox', { name: 'Search gas stations' }), { target: { value: 'west covina costco gas station' } })
  fireEvent.click(screen.getByRole('button', { name: 'Search' }))
  expect(await screen.findByText('Costco Gasoline')).toBeInTheDocument()
  expect(search).toHaveBeenCalledWith(result.snapshot, result.signature, 'west covina costco gas station', expect.any(AbortSignal))
  fireEvent.click(screen.getByRole('button', { name: 'Add to comparison' }))
  await waitFor(() => expect(add).toHaveBeenCalledWith('west covina costco gas station', 'west-covina'))
  expect(await screen.findByRole('status')).toHaveTextContent('Added below')
  vi.restoreAllMocks()
})

it('keeps the current comparison on search failure and allows retry', async () => {
  vi.spyOn(api, 'searchStations').mockRejectedValue(new Error('offline'))
  const result = fixture as unknown as SmartResult
  render(<I18nProvider locale="en"><NamedStationSearch result={result} disabled={false} onAdd={vi.fn()} /></I18nProvider>)
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'Costco' } })
  fireEvent.click(screen.getByRole('button', { name: 'Search' }))
  expect(await screen.findByRole('status')).toHaveTextContent('current comparisons are unchanged')
  expect(screen.getByRole('button', { name: 'Search' })).toBeEnabled()
  vi.restoreAllMocks()
})

it('explains when an explicitly selected station has no usable price', () => {
  const result = structuredClone(fixture) as unknown as SmartResult
  result.snapshot.query.comparison_station_ids = ['google_places:west-covina']
  result.snapshot.inventory = [candidate]
  render(<I18nProvider locale="en"><NamedStationSearch result={result} disabled={false} onAdd={vi.fn()} /></I18nProvider>)
  expect(screen.getByText('Costco Gasoline')).toBeInTheDocument()
  expect(screen.getByText('Added to comparison')).toBeInTheDocument()
  expect(screen.getByText(/No price/)).toBeInTheDocument()
})
