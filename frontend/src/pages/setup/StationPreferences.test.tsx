import { fireEvent, render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { I18nProvider } from '../../shared/ui/i18n/I18nProvider'
import { DEFAULT_PREFS, normalizePrefs } from '../../entities/profile/prefs'
import { StationPreferences } from './StationPreferences'

it('moves a preferred brand into the excluded list without conflicting choices', () => {
  const update = vi.fn()
  render(<I18nProvider locale="en"><StationPreferences prefs={{ ...DEFAULT_PREFS, preferredBrands: ['Shell'] }} update={update} /></I18nProvider>)
  fireEvent.change(screen.getByRole('combobox', { name: 'Shell' }), { target: { value: 'exclude' } })
  expect(update).toHaveBeenCalledWith({ excludedBrands: ['Shell'], preferredBrands: [] })
})

it('names both search fields', () => {
  render(<I18nProvider locale="en"><StationPreferences prefs={DEFAULT_PREFS} update={vi.fn()} /></I18nProvider>)
  expect(screen.getAllByRole('searchbox').map(field => field.getAttribute('aria-label'))).toEqual(['Search brands', 'Search station name, brand or address'])
})

it('restores defaults and rejects invalid saved lists', () => {
  expect(normalizePrefs({ excludedBrands: 'Shell', preferredBrands: [null, ' Shell ', 'Shell'] })).toMatchObject({ excludedBrands: [], preferredBrands: ['Shell'], excludedStations: [] })
})
