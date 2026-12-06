import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from './api.js'
import { currentLang, t } from './i18n.js'
import Icon from './icons.jsx'
import { listen, speak, stopSpeaking, unlockAudio } from './voice.js'

/* The languages of the live interpreter (the server has the same list: LANGUAGES in backend/app/main.py)
   and the locale used to listen to each. */
export const INTERP_LANGS = {
  de: 'de-DE', en: 'en-US', bn: 'bn-BD', fr: 'fr-FR', es: 'es-ES', it: 'it-IT', pt: 'pt-BR', nl: 'nl-NL', pl: 'pl-PL',
  tr: 'tr-TR', ru: 'ru-RU', uk: 'uk-UA', ar: 'ar-SA', hi: 'hi-IN', ur: 'ur-PK', zh: 'zh-CN', ja: 'ja-JP',
}
const SAVED = 'simon_interp'

function languageName(code) {
  try { return new Intl.DisplayNames([currentLang()], { type: 'language' }).of(code) } catch { return code.toUpperCase() }
}

function startPair(source, target) {
  let saved = {}
  try { saved = JSON.parse(localStorage.getItem(SAVED)) || {} } catch { /* private mode */ }
  const a = INTERP_LANGS[source] ? source : INTERP_LANGS[saved.a] ? saved.a : currentLang()
  let b = INTERP_LANGS[target] ? target : INTERP_LANGS[saved.b] ? saved.b : 'en'
  if (b === a) b = a === 'en' ? 'de' : 'en'
  return [a, b]
}

/**
 * Live interpreter: two people, two languages. Each side taps its microphone and talks; Simon writes it out,
 * translates it (free AI models) and says it aloud in the other language.
 */
export default function Interpreter({ source, target, onClose }) {
  const [[a, b], setPair] = useState(() => startPair(source, target))
  const [entries, setEntries] = useState([]) // { id, from, to, text, translation, state: busy | ok | bad }
  const [active, setActive] = useState(null) // the side that is talking: 'a' | 'b'
  const [live, setLive] = useState('')
  const [note, setNote] = useState('')
  const stop = useRef(null)
  const end = useRef(null)

  useEffect(() => { try { localStorage.setItem(SAVED, JSON.stringify({ a, b })) } catch { /* private mode */ } }, [a, b])
  useEffect(() => { end.current?.scrollIntoView({ behavior: 'smooth', block: 'end' }) }, [entries, live])
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => { window.removeEventListener('keydown', onKey); stop.current?.(); stopSpeaking() }
  }, [onClose])

  const setLang = (side, code) => setPair(([x, y]) => {
    if (side === 'a') return code === y ? [code, x] : [code, y]
    return code === x ? [y, code] : [x, code]
  })

  const say = (text, lang) => { stopSpeaking(); speak(text, INTERP_LANGS[lang]) }

  const talk = async (side) => {
    if (active) { stop.current?.(); return } // tap again: finished talking
    stopSpeaking()
    unlockAudio()
    const from = side === 'a' ? a : b
    const to = side === 'a' ? b : a
    setNote('')
    setActive(side)
    setLive('')
    let text = ''
    try {
      const l = listen(INTERP_LANGS[from], { onInterim: setLive })
      stop.current = l.stop
      text = ((await l.promise) || '').trim()
    } catch (x) {
      setNote(/not-allowed|denied|permission/i.test(x.message) ? t('micDenied') : t('interpNotHeard'))
    }
    stop.current = null
    setActive(null)
    setLive('')
    if (!text) return
    const id = `${Date.now()}-${Math.random()}`
    setEntries((e) => [...e, { id, from, to, text, translation: '', state: 'busy' }])
    try {
      const r = await api('/translate', { method: 'POST', body: { text, source: from, target: to } })
      setEntries((e) => e.map((x) => (x.id === id ? { ...x, translation: r.text, state: 'ok' } : x)))
      say(r.text, to)
    } catch (x) {
      setEntries((e) => e.map((y) => (y.id === id ? { ...y, translation: x.message, state: 'bad' } : y)))
    }
  }

  const select = (side, value) => (
    <select value={value} onChange={(e) => setLang(side, e.target.value)} disabled={!!active}
            aria-label={side === 'a' ? t('interpLangA') : t('interpLangB')}>
      {Object.keys(INTERP_LANGS).map((code) => <option key={code} value={code}>{languageName(code)}</option>)}
    </select>
  )

  return createPortal(
    <div className="interp" role="dialog" aria-modal="true" aria-label={t('interpTitle')}>
      <header className="interp-head">
        <Icon name="globe" size={22} />
        <b>{t('interpTitle')}</b>
        <span className="grow" />
        <button type="button" className="cbtn" onClick={onClose} aria-label={t('lookClose')} title={t('lookClose')} autoFocus>
          <Icon name="x" size={22} />
        </button>
      </header>
      <div className="interp-langs">
        {select('a', a)}
        <button type="button" className="cbtn" onClick={() => setPair(([x, y]) => [y, x])} disabled={!!active}
                aria-label={t('interpSwap')} title={t('interpSwap')}>
          <Icon name="swap" size={20} />
        </button>
        {select('b', b)}
      </div>
      <div className="interp-log" aria-live="polite">
        {entries.length === 0 && !live && <p className="interp-hint">{t('interpHint')}</p>}
        {entries.map((x) => (
          <div key={x.id} className={`interp-entry ${x.from === a ? 'side-a' : 'side-b'} ${x.state}`}>
            <small>{languageName(x.from)} → {languageName(x.to)}</small>
            <p className="said">{x.text}</p>
            <p className="said-to">
              {x.state === 'busy' ? <span className="dots"><i /><i /><i /></span> : x.translation}
              {x.state === 'ok' && (
                <button type="button" className="replay" onClick={() => say(x.translation, x.to)} aria-label={t('readAloud')} title={t('readAloud')}>
                  <Icon name="speaker" size={15} />
                </button>
              )}
            </p>
          </div>
        ))}
        {live && <div className={`interp-entry live ${active === 'a' ? 'side-a' : 'side-b'}`}><p className="said">{live}</p></div>}
        <div ref={end} />
      </div>
      {note && <p className="interp-note" role="alert">{note}</p>}
      <div className="interp-mics">
        {['a', 'b'].map((side) => {
          const code = side === 'a' ? a : b
          const on = active === side
          return (
            <button key={side} type="button" className={`interp-mic${on ? ' on' : ''}`} onClick={() => talk(side)}
                    disabled={!!active && !on} aria-pressed={on}>
              <Icon name={on ? 'check' : 'mic'} size={26} />
              <span>{on ? t('interpListening') : languageName(code)}</span>
            </button>
          )
        })}
      </div>
    </div>,
    document.body,
  )
}
