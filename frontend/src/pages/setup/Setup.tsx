import { GasPumpIcon } from '@phosphor-icons/react'
import { Button } from '../../shared/ui'
import { useI18n } from '../../shared/ui'
import type { Prefs } from '../../entities/profile'
import { PreferencesForm } from './PreferencesForm'

export function Setup({ prefs, update }: { prefs: Prefs; update: (change: Partial<Prefs>) => void }) {
  const { t } = useI18n()
  const ready = Boolean(prefs.vehicle || prefs.mpg)
  return (
    <main className="mx-auto flex min-h-[100dvh] w-full max-w-5xl flex-col px-4 pb-10 pt-8 sm:pt-10">
      <div className="flex items-center gap-2 text-ink">
        <GasPumpIcon size={22} weight="fill" className="text-ink" />
        <span className="text-[15px] font-semibold tracking-tight">{t('app.name')}</span>
      </div>
      <h1 className="mt-6 text-2xl font-semibold leading-tight tracking-tight text-ink sm:text-[26px]">{t('setup.title')}</h1>
      <p className="mt-2 max-w-[65ch] text-[15px] leading-relaxed text-muted">
        {t('setup.lead')}
      </p>
      <div className="mt-8">
        <PreferencesForm prefs={prefs} update={update} />
      </div>
      <div className="mt-6 flex flex-col items-center gap-3 sm:flex-row sm:justify-end">
        <button
          type="button"
          onClick={() => update({ onboarded: true })}
          className="text-sm text-muted underline hover:text-ink px-2 py-1 self-center sm:self-auto"
        >
          {t('setup.skip')}
        </button>
        <Button className="h-12 w-full sm:w-72" disabled={!ready} onClick={() => update({ onboarded: true })}>
          {t('setup.submit')}
        </Button>
      </div>
      <p className="mt-3 text-center text-[13px] text-muted lg:self-end lg:text-right">{t('app.locationPrivacy')}</p>
    </main>
  )
}
