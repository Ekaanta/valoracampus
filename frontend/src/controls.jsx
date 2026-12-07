import { t, useLang } from './i18n.js'
import { useTheme } from './theme.js'
import Icon from './icons.jsx'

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

/** The theme switch: moon | sun, the same size and look as the language switch. */
export function ThemeSwitch({ className = '' }) {
  const [theme, toggle] = useTheme()
  const label = theme === 'dark' ? t('toLight') : t('toDark')
  return (
    <button type="button" role="switch" aria-checked={theme === 'light'} className={`lang-switch theme-switch is-${theme} ${className}`}
            onClick={toggle} aria-label={label} title={label}>
      <i aria-hidden="true" />
      <span className={theme === 'dark' ? 'on' : ''}><Icon name="moon" size={18} /></span>
      <span className={theme === 'light' ? 'on' : ''}><Icon name="sun" size={18} /></span>
    </button>
  )
}
