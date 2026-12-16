import { AsyncPanel } from './shared/ui'
import { lazy, useEffect, useState } from 'react'
import { Setup } from './pages/setup'
import { reloadStorage } from './shared/storage'
import { useBrowserLocale, useI18n } from './shared/ui'
import { I18nProvider } from './shared/ui'
import { getLocalProfile } from './features/backup'
import { usePrefs } from './entities/profile'
import { VehicleIdentityContext, useEncryptedVehicleIdentity } from './entities/vehicle'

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
