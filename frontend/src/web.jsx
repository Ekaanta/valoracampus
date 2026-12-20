/* =============================================================================
 * SIMON'S BROWSER WINDOW AND VIDEO PLAYER
 *
 * - Links Simon shows (sources, news, a web page he opens) open in the app's own browser window, a frame
 *   inside Simon, instead of leaving the app. Many sites forbid being shown inside another app
 *   (Google, Instagram, banks ...): the server checks that first, and those get a button that opens Safari.
 * - Videos (YouTube, Vimeo) play in an embedded player. On the iPhone one tap on play opens the video in
 *   fullscreen (the player is asked for playsinline=0); elsewhere the player itself goes fullscreen.
 * - While the browser window is open or a video plays, Simon does not listen and stops talking, so the
 *   video's sound is not taken for the user's voice.
 * ========================================================================== */
import { useEffect, useRef, useState, useSyncExternalStore } from 'react'
import { createPortal } from 'react-dom'
import { api } from './api.js'
import { t } from './i18n.js'
import Icon from './icons.jsx'

// ------------------------------------------------------------------ shared state
const state = { page: null, playing: new Set() } // page: { url, title, embed?, frameable? } open in the window
const listeners = new Set()
let snapshot = { page: null, busy: false }
const emit = () => {
  snapshot = { page: state.page, busy: !!state.page || state.playing.size > 0 }
  listeners.forEach((f) => f())
}
const subscribe = (f) => { listeners.add(f); return () => listeners.delete(f) }
/** { page, busy }: busy while the browser window is open or a video plays (Simon then does not listen). */
export const useWeb = () => useSyncExternalStore(subscribe, () => snapshot)

/** Opens a web address in Simon's browser window. */
export function openWeb(url, extra = {}) {
  if (!/^https?:\/\//i.test(url || '')) return
  state.page = { url, ...extra }
  emit()
}
export function closeWeb() { state.page = null; emit() }
const setPlaying = (id, on) => { if (on) state.playing.add(id); else state.playing.delete(id); emit() }

/** Links that stay outside (maps, calendars, mail, files): these never work inside a frame. */
const OUTSIDE = /^(https?:\/\/)?([\w-]+\.)*(google\.[a-z.]+\/maps|maps\.google|maps\.apple|goo\.gl\/maps|calendar\.google|outlook\.(live|office)|wa\.me|t\.me)|^(mailto|tel|sms|webcal|data|blob):/i
export const opensInside = (url) => /^https?:\/\//i.test(url || '') && !OUTSIDE.test(url) && new URL(url, location.href).origin !== location.origin

/** One click handler for the whole app: every outgoing link opens in Simon's browser window. */
export function catchLinks(e) {
  if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return
  const a = e.target.closest?.('a[href]')
  if (!a || a.hasAttribute('download') || a.dataset.outside != null) return
  const url = a.href
  if (!opensInside(url)) return
  e.preventDefault()
  openWeb(url, { title: a.getAttribute('title') || a.textContent?.trim().slice(0, 80) || '' })
}

const host = (url) => { try { return new URL(url).hostname.replace(/^www\./, '') } catch { return url } }

/** Opens the address in Safari (or the phone's browser), outside the app. */
function openOutside(url) {
  const w = window.open(url, '_blank', 'noopener')
  if (!w) location.href = url
}

const ALLOW = 'autoplay; fullscreen; picture-in-picture; encrypted-media; accelerometer; gyroscope; clipboard-write; web-share'

// ------------------------------------------------------------------ the browser window
export function WebWindow() {
  const { page } = useWeb()
  const [check, setCheck] = useState(null) // { frameable, embed, url, title } from the server
  const [reload, setReload] = useState(0)
  const [loaded, setLoaded] = useState(false)

  useEffect(() => {
    if (!page) return undefined
    setLoaded(false)
    let gone = false
    if (page.frameable != null || page.embed) setCheck({ frameable: page.frameable ?? true, embed: page.embed, url: page.url, title: page.title })
    else {
      setCheck(null)
      api(`/web/check?url=${encodeURIComponent(page.url)}`)
        .then((r) => { if (!gone) setCheck(r) })
        .catch(() => { if (!gone) setCheck({ frameable: true, url: page.url }) }) // check not possible: just try
    }
    // the phone's back button and Escape close the window, not the app
    const onKey = (e) => { if (e.key === 'Escape') closeWeb() }
    const onBack = () => closeWeb()
    window.history.pushState({ webwindow: true }, '')
    window.addEventListener('keydown', onKey)
    window.addEventListener('popstate', onBack)
    return () => {
      gone = true
      window.removeEventListener('keydown', onKey)
      window.removeEventListener('popstate', onBack)
      if (window.history.state?.webwindow) window.history.back()
    }
  }, [page])

  if (!page) return null
  const url = check?.url || page.url
  const src = check?.embed || url
  const title = page.title || check?.title || host(url)
  return createPortal(
    <div className="webwin" role="dialog" aria-modal="true" aria-label={title}>
      <div className="webwin-bar">
        <span className="webwin-lock"><Icon name="globe" size={16} /></span>
        <span className="webwin-title grow"><b>{title}</b><small>{host(url)}</small></span>
        <button type="button" className="cbtn" onClick={() => { setLoaded(false); setReload((n) => n + 1) }} aria-label={t('webReload')} title={t('webReload')}>
          <Icon name="swap" size={19} />
        </button>
        <button type="button" className="cbtn" onClick={() => openOutside(url)} aria-label={t('webOutside')} title={t('webOutside')}>
          <Icon name="external" size={19} />
        </button>
        <button type="button" className="cbtn" onClick={closeWeb} aria-label={t('close')} title={t('close')} autoFocus>
          <Icon name="x" size={22} />
        </button>
      </div>
      <div className="webwin-body">
        {!check ? <div className="webwin-note"><span className="webwin-spin" /><p>{t('webLoading')}</p></div>
          : check.frameable ? (
            <>
              {!loaded && <div className="webwin-note under"><span className="webwin-spin" /></div>}
              <iframe key={`${src}|${reload}`} src={src} title={title} allow={ALLOW} allowFullScreen
                      referrerPolicy="strict-origin-when-cross-origin" onLoad={() => setLoaded(true)} />
            </>
          ) : (
            <div className="webwin-note">
              <Icon name="warn" size={30} />
              <p><b>{host(url)}</b> {t('webBlocked')}</p>
              <button type="button" className="btn primary" onClick={() => openOutside(url)}>
                <Icon name="external" size={16} /> {t('webOpenSafari')}
              </button>
            </div>
          )}
      </div>
    </div>,
    document.body,
  )
}

// ------------------------------------------------------------------ video player
/** One video: its picture with a play button; a tap starts the player (and fullscreen where the phone allows). */
export function VideoPlayer({ video, big = false }) {
  const [on, setOn] = useState(false)
  const box = useRef(null)
  const id = useRef(Math.random().toString(36).slice(2)).current
  useEffect(() => { setPlaying(id, on); return () => setPlaying(id, false) }, [on, id])
  useEffect(() => { setOn(false) }, [video.embed])
  const start = () => {
    setOn(true)
    // fullscreen right away where the browser lets a page do that (Android, computers, iPad); on the
    // iPhone the player opens fullscreen itself when play is tapped
    if (!/iPhone|iPod/.test(navigator.userAgent)) {
      const el = box.current
      const go = el?.requestFullscreen || el?.webkitRequestFullscreen
      try { go?.call(el)?.catch?.(() => {}) } catch { /* not allowed: plays in the window */ }
    }
  }
  return (
    <figure className={big ? 'vplayer big' : 'vplayer'}>
      <div className="vplayer-box" ref={box}>
        {on
          ? <iframe src={video.embed} title={video.title} allow={ALLOW} allowFullScreen referrerPolicy="strict-origin-when-cross-origin" />
          : (
            <button type="button" className="vplayer-start" onClick={start} aria-label={`${t('webPlay')}: ${video.title}`}>
              {video.thumb && <img src={video.thumb} alt="" loading="lazy" onError={(e) => { e.currentTarget.style.visibility = 'hidden' }} />}
              <span className="vplayer-play"><Icon name="play" size={26} /></span>
              {video.duration && <span className="vplayer-time">{video.duration}</span>}
            </button>
          )}
      </div>
      <figcaption>
        <span className="grow"><b>{video.title}</b>{video.publisher && <small>{video.publisher}</small>}</span>
        {on && <button type="button" className="cbtn" onClick={() => setOn(false)} aria-label={t('webStop')} title={t('webStop')}><Icon name="stop" size={18} /></button>}
      </figcaption>
    </figure>
  )
}

/** Videos Simon found: one large player, or a list to pick from (the picked one plays on top). */
export function VideosCard({ card, big = false }) {
  const items = card.items || []
  const [pick, setPick] = useState(0)
  if (!items.length) return null
  if (items.length === 1) return <div className="videos one"><VideoPlayer video={items[0]} big={big} /></div>
  return (
    <div className="videos">
      <VideoPlayer video={items[pick]} big={big} />
      <div className="videos-list">
        {items.map((v, k) => k !== pick && (
          <button key={v.id || k} type="button" className="videos-item" onClick={() => setPick(k)}>
            <span className="videos-thumb">{v.thumb && <img src={v.thumb} alt="" loading="lazy" onError={(e) => { e.currentTarget.style.visibility = 'hidden' }} />}{v.duration && <i>{v.duration}</i>}</span>
            <span className="grow"><b>{v.title}</b><small>{v.publisher}</small></span>
          </button>
        ))}
      </div>
    </div>
  )
}

/** A web page Simon opened: shown right here in a frame (or a button to Safari when the site forbids that). */
export function WebCard({ card, big = false }) {
  const [reload, setReload] = useState(0)
  const src = card.embed || card.url
  return (
    <div className={big ? 'webcard big' : 'webcard'}>
      <div className="webcard-bar">
        <span className="webwin-lock"><Icon name="globe" size={15} /></span>
        <span className="webwin-title grow"><b>{card.title || host(card.url)}</b><small>{host(card.url)}</small></span>
        {card.frameable && <button type="button" className="cbtn" onClick={() => setReload((n) => n + 1)} aria-label={t('webReload')} title={t('webReload')}><Icon name="swap" size={17} /></button>}
        {card.frameable && <button type="button" className="cbtn" onClick={() => openWeb(card.url, card)} aria-label={t('webBig')} title={t('webBig')}><Icon name="expand" size={17} /></button>}
        <button type="button" className="cbtn" onClick={() => openOutside(card.url)} aria-label={t('webOutside')} title={t('webOutside')}><Icon name="external" size={17} /></button>
      </div>
      {card.frameable
        ? <iframe key={reload} src={src} title={card.title || card.url} allow={ALLOW} allowFullScreen referrerPolicy="strict-origin-when-cross-origin" />
        : (
          <div className="webwin-note">
            <p><b>{host(card.url)}</b> {t('webBlocked')}</p>
            <button type="button" className="btn primary" onClick={() => openOutside(card.url)}>
              <Icon name="external" size={16} /> {t('webOpenSafari')}
            </button>
          </div>
        )}
    </div>
  )
}
