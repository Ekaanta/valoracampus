import React from 'react'
import { createRoot } from 'react-dom/client'
import App from './App.jsx'
import './styles.css'

// The sphere keeps one size: the screen height when Simon opens decides it once (CSS --vh0). The keyboard,
// the browser's toolbars or an opened menu do not change it; only turning the phone (a new width) does.
let fixedWidth = window.innerWidth
let fixedHeight = window.innerHeight
const fixHeight = () => { fixedHeight = window.innerHeight; document.documentElement.style.setProperty('--vh0', `${fixedHeight}px`) }
// the on-screen keyboard: the page gets much shorter at the same width (the sphere then fits the space left)
const keyboard = () => document.documentElement.classList.toggle('keyboard', window.innerHeight < fixedHeight - 150)
fixHeight()
// the Home Screen app can open one status bar short and grow to full height a moment later: size the sphere for that
const installed = window.matchMedia?.('(display-mode: standalone), (display-mode: fullscreen)').matches
const onResize = () => {
  if (window.innerWidth !== fixedWidth) { fixedWidth = window.innerWidth; fixHeight() }
  else if (installed && window.innerHeight > fixedHeight) fixHeight()
  keyboard()
}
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
