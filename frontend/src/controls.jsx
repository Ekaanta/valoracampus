import { useEffect, useState } from 'react'
import { createPortal } from 'react-dom'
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

/** A picture that opens full screen; closes with the X, a tap beside it, Escape or the phone's back button. */
export function ZoomImage({ src, alt, className, lazy = false, full }) {
  const [open, setOpen] = useState(false)
  useEffect(() => {
    if (!open) return undefined
    const onKey = (e) => { if (e.key === 'Escape') setOpen(false) }
    const onBack = () => setOpen(false)
    window.history.pushState({ lightbox: true }, '') // the phone's back button closes the picture, not the app
    window.addEventListener('keydown', onKey)
    window.addEventListener('popstate', onBack)
    return () => {
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('popstate', onBack)
      if (window.history.state?.lightbox) window.history.back()
    }
  }, [open])
  return (
    <>
      <button type="button" className={className} onClick={() => setOpen(true)} aria-label={t('openPicture')} title={t('openPicture')}>
        <img src={src} alt={alt} loading={lazy ? 'lazy' : undefined} />
      </button>
      {open && createPortal(
        <div className="lightbox" role="dialog" aria-modal="true" aria-label={t('openPicture')} onClick={() => setOpen(false)}>
          <img src={full || src} alt={alt} onClick={(e) => e.stopPropagation()}
               onError={(e) => { if (full && e.currentTarget.src !== new URL(src, window.location.href).href) e.currentTarget.src = src }} />
          <div className="lightbox-actions" onClick={(e) => e.stopPropagation()}>
            <DownloadButton className="cbtn" url={full || src} size={22} />
            <button type="button" className="cbtn" onClick={() => setOpen(false)} aria-label={t('close')} title={t('close')} autoFocus>
              <Icon name="x" size={22} />
            </button>
          </div>
        </div>,
        document.body,
      )}
    </>
  )
}

const isIOS = () => /iPad|iPhone|iPod/.test(navigator.userAgent) || (navigator.platform === 'MacIntel' && navigator.maxTouchPoints > 1)

/**
 * Saves a file. On iPhone and iPad a plain download link opens the file inside the installed app with no way
 * back, so there the share sheet opens instead (Save to Files, Mail, AirDrop ...); elsewhere it downloads.
 */
export async function downloadFile(url, name, token) {
  const res = await fetch(url, token ? { headers: { Authorization: `Bearer ${token}` } } : undefined)
  if (!res.ok) throw new Error(`download failed (${res.status})`)
  const blob = await res.blob()
  const ext = (blob.type.split('/')[1] || 'bin').split(/[;+]/)[0].replace('jpeg', 'jpg')
  const fileName = name || `simon-${url.split('/').pop()}.${ext}`
  if (isIOS()) {
    const file = new File([blob], fileName, { type: blob.type })
    if (navigator.canShare?.({ files: [file] })) {
      try { await navigator.share({ files: [file] }); return } catch (x) { if (x?.name === 'AbortError') return }
    }
  }
  const href = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = href
  a.download = fileName
  document.body.appendChild(a)
  a.click()
  a.remove()
  setTimeout(() => URL.revokeObjectURL(href), 30000)
}

/** A download button (see downloadFile). */
export function DownloadButton({ url, name, token, className = 'icon-btn', size = 18, label = false }) {
  const [busy, setBusy] = useState(false)
  return (
    <button type="button" className={className} disabled={busy} aria-label={t('download')} title={t('download')}
            onClick={async (e) => {
              e.stopPropagation()
              setBusy(true)
              try { await downloadFile(url, name, token) } catch { window.open(url, '_blank') } finally { setBusy(false) }
            }}>
      <Icon name="arrowDown" size={size} />{label && <> {t('download')}</>}
    </button>
  )
}
