import { fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { DEFAULT_PREFS } from '../../entities/profile/prefs'
import { api } from '../../shared/api'
import { I18nProvider } from '../../shared/ui/i18n/I18nProvider'
import type { Locale } from '../../shared/ui/i18n/index'
import { LifeZones } from './LifeZones'

afterEach(() => vi.restoreAllMocks())

it.each<[Locale, string, string, string]>([
  ['en', 'Home', 'Work', 'Cancel'],
  ['es', 'Casa', 'Trabajo', 'Cancelar'],
  ['ja', '自宅', '職場', 'キャンセル'],
  ['zh-TW', '住家', '公司', '取消'],
])('suggests zone names in the selected language (%s)', (locale, home, work, cancel) => {
  render(<I18nProvider locale={locale}><LifeZones prefs={DEFAULT_PREFS} /></I18nProvider>)
  for (const name of [home, work]) {
    fireEvent.click(screen.getByRole('button', { name: `+ ${name}` }))
    expect(screen.getByRole('textbox', { name })).toHaveValue(name)
    fireEvent.click(screen.getByRole('button', { name: cancel }))
  }
})

it('explains a failed lookup instead of showing an error code', async () => {
  vi.spyOn(api, 'resolveLocation').mockRejectedValue(new Error('offline'))
  render(<I18nProvider locale="en"><LifeZones prefs={DEFAULT_PREFS} /></I18nProvider>)
  fireEvent.click(screen.getByRole('button', { name: '+ Home' }))
  fireEvent.click(screen.getByRole('button', { name: 'Add zone' }))
  expect(await screen.findByRole('alert')).toHaveTextContent('Location search is unavailable. Retry or use device location.')
})
