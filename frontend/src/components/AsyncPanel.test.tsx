import { lazy } from 'react'
import { render, screen } from '@testing-library/react'
import { expect, it, vi } from 'vitest'
import { AsyncPanel } from './AsyncPanel'

it('contains a failed chunk download so the rest of the app stays usable', async () => {
  const errors = vi.spyOn(console, 'error').mockImplementation(() => {})
  const Unavailable = lazy(() => Promise.reject(new Error('Failed to fetch dynamically imported module')))
  render(<><p>Existing station comparison</p><AsyncPanel><Unavailable /></AsyncPanel></>)
  expect(await screen.findByRole('alert')).toHaveTextContent('other tabs')
  expect(screen.getByText('Existing station comparison')).toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument()
  errors.mockRestore()
})
