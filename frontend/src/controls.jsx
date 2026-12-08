import { useEffect, useState } from 'react'
import { t, useLang } from './i18n.js'
import { setVoicePrefs, talkOverOn, voiceDebug } from './voice.js'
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

/** Talking over Simon (he stops when you talk) or taking turns (a tap stops him): Off | On. */
export function TalkOverSwitch() {
  const [on, setOn] = useState(talkOverOn)
  const flip = () => { const v = !on; setVoicePrefs({ talkOver: v }); setOn(v) }
  return (
    <button type="button" role="switch" aria-checked={on} className={`lang-switch onoff is-${on ? 'on' : 'off'}`}
            onClick={flip} aria-label={t('talkOver')} title={t('talkOver')}>
      <i aria-hidden="true" />
      <span className={on ? '' : 'on'}>{t('offShort')}</span>
      <span className={on ? 'on' : ''}>{t('onShort')}</span>
    </button>
  )
}

/** ?voicedebug=1: what the microphone heard and what Simon did with it, on the screen. */
export function VoiceDebug() {
  const [items, setItems] = useState(voiceDebug.items)
  useEffect(() => {
    voiceDebug.listeners.add(setItems)
    return () => { voiceDebug.listeners.delete(setItems) }
  }, [])
  if (!voiceDebug.on) return null
  return (
    <div className="voice-debug" aria-hidden="true">
      <b>voice debug · {talkOverOn() ? 'talk over Simon' : 'taking turns'} · ?voicedebug=0 ends it</b>
      {items.map((x, i) => <div key={i}>{x}</div>)}
    </div>
  )
}

/** A password field with an eye button that shows or hides what was typed. */
export function PasswordInput(props) {
  const [show, setShow] = useState(false)
  const label = show ? t('hidePw') : t('showPw')
  return (
    <span className="pw-field">
      <input {...props} type={show ? 'text' : 'password'} autoCapitalize="none" autoCorrect="off" spellCheck={false} />
      <button type="button" className="pw-eye" onClick={() => setShow(!show)} aria-label={label} title={label} aria-pressed={show}>
        <Icon name={show ? 'eyeOff' : 'eye'} size={20} />
      </button>
    </span>
  )
}
