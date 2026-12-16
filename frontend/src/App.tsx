import { AsyncPanel } from './components/AsyncPanel'
import { lazy, useEffect, useState } from 'react'
import { Setup } from './features/setup/Setup'
import { reloadStorage } from './shared/storage'
import { useBrowserLocale, useI18n } from './i18n'
import { I18nProvider } from './i18n/I18nProvider'
import { getLocalProfile } from './lib/localProfile'
import { usePrefs } from './lib/prefs'
import { VehicleIdentityContext, useEncryptedVehicleIdentity } from './lib/vehicleIdentity'

const ServiceTabs = lazy(() => import('./ServiceTabs').then(m => ({ default: m.ServiceTabs })))

function StorageNotice() {
  const { t } = useI18n()
  const [reload, setReload] = useState(false)
  useEffect(() => {
    const show = () => setReload(true)
    window.addEventListener(reloadStorage, show)
    return () => window.removeEventListener(reloadStorage, show)
  }, [])
  return reload ? <div role="alert" className="p-3 text-center text-sm">
    <button className="underline" onClick={() => window.location.reload()}>{t('storage.reload')}</button>
  </div> : null
}

export default function App() {
  const [prefs, update, replace] = usePrefs()
  const browserLocale = useBrowserLocale()
  const identityState = useEncryptedVehicleIdentity(prefs.vehicle?.id ?? null)
  useEffect(() => { void getLocalProfile().catch(() => {}) }, [])
  return <I18nProvider locale={prefs.locale ?? browserLocale}>
    <StorageNotice />
    <VehicleIdentityContext.Provider value={identityState}>
      {prefs.onboarded ? (
        <AsyncPanel>
          <ServiceTabs prefs={prefs} update={update} replace={replace} />
        </AsyncPanel>
      ) : (
        <Setup prefs={prefs} update={update} />
      )}
    </VehicleIdentityContext.Provider>
  </I18nProvider>
}
