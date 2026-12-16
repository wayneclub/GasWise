import { Component, Suspense, type ReactNode } from 'react'
import { useI18n } from './i18n/index'
import { Button } from './ui'

class PanelBoundary extends Component<{ children: ReactNode; message: string; retry: string }, { failed: boolean }> {
  state = { failed: false }
  static getDerivedStateFromError() { return { failed: true } }
  render() {
    if (this.state.failed) return <div role="alert" className="flex flex-col items-start gap-3 p-5 text-sm text-muted">
      <p>{this.props.message}</p>
      <Button variant="secondary" onClick={() => window.location.reload()}>{this.props.retry}</Button>
    </div>
    return this.props.children
  }
}

/** A failed lazy import must not take down already loaded tabs and their price snapshot. */
export function AsyncPanel({ children }: { children: ReactNode }) {
  const { t } = useI18n()
  return <PanelBoundary message={t('network.panelFailed')} retry={t('state.retry')}>
    <Suspense fallback={<p role="status" className="p-5 text-sm text-muted">{t('ui.loading')}</p>}>{children}</Suspense>
  </PanelBoundary>
}
