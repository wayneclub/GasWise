import { AsyncPanel } from '../../shared/ui'
import { lazy, type ComponentProps } from 'react'

const Details = lazy(() => import('./StationDetails').then(m => ({ default: m.StationDetails })))

export function StationDetails(props: ComponentProps<typeof Details>) {
  if (!props.open) return null
  return <AsyncPanel><Details {...props} /></AsyncPanel>
}
