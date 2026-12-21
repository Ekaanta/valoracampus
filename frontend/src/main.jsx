import React from 'react'
import { createRoot } from 'react-dom/client'
import App from './App.jsx'
import './styles.css'

// The sphere keeps one size: the screen height when Simon opens decides it once (CSS --vh0). The keyboard,
// the browser's toolbars or an opened menu do not change it; only turning the phone (a new width) does.
/* The app's height (CSS --app-h). An iPhone home-screen app with the see-through status bar is told a page
   about one status bar shorter than the screen (an iOS bug; it shows as an empty strip at the bottom on some
   phones, e.g. the iPhone 15 Pro). There the real screen height is used. The keyboard makes the page much
   shorter: then the reported height counts as before. */
const iosApp = /iPhone|iPad|iPod/.test(navigator.userAgent)
  && (window.navigator.standalone === true || window.matchMedia?.('(display-mode: standalone)').matches)
if (iosApp) document.documentElement.classList.add('ios-app')
const appHeight = () => {
  const reported = Math.max(window.innerHeight, document.documentElement.clientHeight)
  if (!iosApp) return reported
  const portrait = window.innerHeight >= window.innerWidth
  const screenH = portrait ? Math.max(screen.width, screen.height) : Math.min(screen.width, screen.height)
  const visible = window.visualViewport?.height || window.innerHeight
  const short = screenH - reported
  return short > 0 && short <= 120 && visible > screenH - 170 ? screenH : reported
}
let fixedWidth = window.innerWidth
let fixedHeight = appHeight()
const setAppHeight = () => document.documentElement.style.setProperty('--app-h', `${appHeight()}px`)
const fixHeight = () => { fixedHeight = appHeight(); document.documentElement.style.setProperty('--vh0', `${fixedHeight}px`) }
// the on-screen keyboard: the page gets much shorter at the same width (the sphere then fits the space left)
const keyboard = () => document.documentElement.classList.toggle('keyboard', window.innerHeight < fixedHeight - 150)
fixHeight()
setAppHeight()
const onResize = () => {
  if (window.innerWidth !== fixedWidth) { fixedWidth = window.innerWidth; fixHeight() }
  setAppHeight()
  keyboard()
}
window.addEventListener('orientationchange', () => setTimeout(onResize, 300))
window.addEventListener('pageshow', () => setTimeout(onResize, 100))
window.addEventListener('resize', onResize)
window.visualViewport?.addEventListener('resize', onResize)
if (window.ResizeObserver) new ResizeObserver(onResize).observe(document.documentElement)

createRoot(document.getElementById('root')).render(<App />)

if ('serviceWorker' in navigator && import.meta.env.PROD) {
  navigator.serviceWorker.register('/sw.js', { updateViaCache: 'none' }).catch(() => {})
}

// An installed app on a phone stays open for days. Whenever SIMON comes back to the screen it checks
// for a newer version and, if there is one, loads it (so every device always shows the latest design).
if (import.meta.env.PROD) {
  const running = [...document.scripts].map((s) => s.src).find((src) => /\/assets\/index-/.test(src)) || ''
  let last = Date.now()
  document.addEventListener('visibilitychange', async () => {
    if (document.visibilityState !== 'visible' || Date.now() - last < 30_000) return
    last = Date.now()
    try {
      const html = await (await fetch('/', { cache: 'no-store' })).text()
      const fresh = html.match(/\/assets\/index-[\w-]+\.js/)
      if (fresh && running && !running.endsWith(fresh[0])) location.reload()
    } catch { /* offline: keep the running version */ }
  })
}
