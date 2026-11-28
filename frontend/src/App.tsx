import { lazy, Suspense, useEffect } from 'react'
import { Setup } from './features/setup/Setup'
import { useBrowserLocale } from './i18n'
import { I18nProvider } from './i18n/I18nProvider'
import { getLocalProfile } from './lib/localProfile'
import { usePrefs } from './lib/prefs'
import { VehicleIdentityContext, useEncryptedVehicleIdentity } from './lib/vehicleIdentity'

const ServiceTabs = lazy(() => import('./ServiceTabs').then(m => ({ default: m.ServiceTabs })))

export default function App() {
  const [prefs, update, replace] = usePrefs()
  const browserLocale = useBrowserLocale()
  const identityState = useEncryptedVehicleIdentity(prefs.vehicle?.id ?? null)
  useEffect(() => { void getLocalProfile().catch(() => {}) }, [])
  return <I18nProvider locale={prefs.locale ?? browserLocale}>
    <VehicleIdentityContext.Provider value={identityState}>
      {prefs.onboarded ? (
        <Suspense fallback={<div role="status" className="p-6 text-center text-muted">GasWise</div>}>
          <ServiceTabs prefs={prefs} update={update} replace={replace} />
        </Suspense>
      ) : (
        <Setup prefs={prefs} update={update} />
      )}
    </VehicleIdentityContext.Provider>
  </I18nProvider>
}
