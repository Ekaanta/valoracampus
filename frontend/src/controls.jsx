import { t, useLang } from './i18n.js'

/** The language switch: DE | EN with a sliding thumb under the active language. */
export function LangToggle({ className = '' }) {
  const [lang, setLang] = useLang()
  return (
    <button type="button" role="switch" aria-checked={lang === 'en'} className={`lang-switch is-${lang} ${className}`}
            onClick={() => setLang(lang === 'de' ? 'en' : 'de')} aria-label={t('langSwitch')} title={t('langSwitch')}>
      <i aria-hidden="true" />
      <span className={lang === 'de' ? 'on' : ''}>DE</span>
      <span className={lang === 'en' ? 'on' : ''}>EN</span>
    </button>
  )
}
