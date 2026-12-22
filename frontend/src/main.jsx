import React from 'react'
import { createRoot } from 'react-dom/client'
import App from './App.jsx'
import './styles.css'
import './video-fit.css'

// The sphere keeps one size: the screen height when Simon opens decides it once (CSS --vh0). The keyboard,
// the browser's toolbars or an opened menu do not change it; only turning the phone (a new width) does.
let fixedWidth = window.innerWidth
let fixedHeight = window.innerHeight
const fixHeight = () => { fixedHeight = window.innerHeight; document.documentElement.style.setProperty('--vh0', `${fixedHeight}px`) }
// the on-screen keyboard: the page gets much shorter at the same width (the sphere then fits the space left)
const keyboard = () => document.documentElement.classList.toggle('keyboard', window.innerHeight < fixedHeight - 150)
fixHeight()
/* Installed on the Home Screen (iPhone 15 Pro and others): iOS can open the app one status bar too short,
   leaving an empty band under the input box. A page as tall as the whole screen (100vh) makes iOS grow the
   app to full height; the layout (100dvh) then fills it. The app is never made taller than the space iOS
   really gives it, so nothing (the input box) is cut off at the bottom. A browser tab keeps 100%. */
const installed = window.matchMedia?.('(display-mode: standalone), (display-mode: fullscreen)').matches
  || window.navigator.standalone === true
if (installed) { document.documentElement.style.height = '100vh'; document.body.style.height = '100vh' }
const onResize = () => {
  if (window.innerWidth !== fixedWidth) { fixedWidth = window.innerWidth; fixHeight() }
  else if (installed && window.innerHeight > fixedHeight) fixHeight() // the app grew to full height a moment after opening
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
