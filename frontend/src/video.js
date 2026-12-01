/* =============================================================================
 * SIMON'S VIDEO STUDIO: short videos with free AI pictures, Simon's voice and subtitles.
 *
 * Simon writes the scenes (narration + picture prompt). The app then
 *   1. makes one picture per scene on the server (free services, see backend/app/media.py),
 *   2. records the narration with Simon's voice (the same voice as in the chat),
 *   3. renders the video in the browser: slow zoom and pan on every picture (Ken Burns), soft
 *      cross-fades, subtitles; the voice-over is mixed in. The result is a real video file
 *      (MP4 where the browser can write it, otherwise WebM) to watch and download.
 * Everything here is free; nothing is uploaded except the picture prompts.
 * ========================================================================== */
import { api } from './api.js'
import { audioContext, ttsBuffer } from './voice.js'

export const VIDEO = {
  sizes: { reel: [720, 1280], landscape: [1280, 720], square: [1080, 1080] }, // pixels per format
  fps: 30,
  pause: 0.45, // seconds of silence before and after each scene's narration
  minScene: 2.8, // shortest scene in seconds
  fade: 0.6, // cross-fade between scenes in seconds
  zoom: 0.09, // how much each picture zooms during its scene
}

const jobs = new Map() // card id -> job (survives switching between voice and text mode)

export const videoJob = (card) => jobs.get(card.id)

/** Starts producing the video for a card (once); returns the job, whose listeners get every change. */
export function startVideo(card) {
  const old = jobs.get(card.id)
  if (old && old.state !== 'error') return old // a failed one can be started again
  const job = { state: 'pictures', done: 0, total: card.scenes.length, progress: 0, pictures: [], url: null, ext: 'webm',
    error: null, listeners: new Set() }
  const emit = (patch) => { Object.assign(job, patch); job.listeners.forEach((f) => f({ ...job })) }
  jobs.set(card.id, job)
  ;(async () => {
    try {
      const shape = card.format === 'landscape' ? 'landscape' : card.format === 'square' ? 'square' : 'portrait'
      const lang = card.lang || 'de'
      // the voice-over is recorded (two scenes at a time) while the pictures are made one after the other
      const voices = limited(card.scenes.map((s) => () => ttsBuffer(s.narration, lang).catch(() => null)), 2)
      const pictures = []
      for (let i = 0; i < card.scenes.length; i++) {
        let url = null
        for (let attempt = 0; attempt < 2 && !url; attempt++) {
          try {
            url = (await api('/video/picture', { method: 'POST', body: { prompt: card.scenes[i].image_prompt, shape } })).url
          } catch { if (attempt === 0) await sleep(4000) } // a free service may need a short pause
        }
        pictures.push(url ? await loadImage(url).catch(() => null) : null)
        emit({ done: i + 1, pictures: pictures.map((p) => p?.src || null) })
      }
      emit({ state: 'voice' })
      const audio = await voices
      emit({ state: 'render', progress: 0 })
      const { blob, ext } = await render(card, pictures, audio, (p) => emit({ progress: p }))
      emit({ state: 'done', url: URL.createObjectURL(blob), ext })
    } catch (err) {
      emit({ state: 'error', error: String(err?.message || err) })
    }
  })()
  return job
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

function loadImage(url) {
  return new Promise((resolve, reject) => {
    const img = new Image()
    img.onload = () => resolve(img)
    img.onerror = reject
    img.src = url
  })
}

/** Runs async tasks with at most `n` at the same time; resolves with the results in order. */
async function limited(tasks, n) {
  const out = new Array(tasks.length)
  let next = 0
  const worker = async () => { while (next < tasks.length) { const i = next++; out[i] = await tasks[i]() } }
  await Promise.all(Array.from({ length: Math.min(n, tasks.length) }, worker))
  return out
}

async function render(card, pictures, audio, onProgress) {
  const ctx = audioContext()
  if (!ctx) throw new Error('Audio is not available in this browser')
  if (ctx.state !== 'running') await ctx.resume()
  const [W, H] = VIDEO.sizes[card.format] || VIDEO.sizes.reel
  const rate = ctx.sampleRate
  const durs = card.scenes.map((s, i) => Math.max(VIDEO.minScene,
    (audio[i]?.duration ?? s.narration.length / 14) + VIDEO.pause * 2))
  const starts = []
  let at = 0.2
  for (const d of durs) { starts.push(at); at += d }
  const total = at + 0.5

  // the whole voice-over as one track
  const off = new OfflineAudioContext(1, Math.ceil(total * rate), rate)
  audio.forEach((buf, i) => {
    if (!buf) return
    const s = off.createBufferSource()
    s.buffer = buf
    s.connect(off.destination)
    s.start(starts[i] + VIDEO.pause)
  })
  const track = await off.startRendering()

  const canvas = document.createElement('canvas')
  canvas.width = W
  canvas.height = H
  const g = canvas.getContext('2d')
  const dest = ctx.createMediaStreamDestination()
  const src = ctx.createBufferSource()
  src.buffer = track
  src.connect(dest)
  const stream = new MediaStream([...canvas.captureStream(VIDEO.fps).getVideoTracks(), ...dest.stream.getAudioTracks()])
  // WebM first: some browsers report MP4 recording as supported and then crash while recording it.
  // Safari records only MP4, so it gets MP4.
  const type = ['video/webm;codecs=vp9,opus', 'video/webm;codecs=vp8,opus', 'video/webm',
    'video/mp4;codecs=avc1.42E01E,mp4a.40.2', 'video/mp4'].find((x) => window.MediaRecorder?.isTypeSupported?.(x)) || ''
  if (!window.MediaRecorder) throw new Error('This browser cannot record videos')
  const rec = new MediaRecorder(stream, type ? { mimeType: type, videoBitsPerSecond: 4_000_000 } : undefined)
  const chunks = []
  rec.ondataavailable = (e) => { if (e.data.size) chunks.push(e.data) }
  const stopped = new Promise((r) => { rec.onstop = r })

  const scene = { card, pictures, durs, starts, total, W, H }
  drawFrame(g, scene, 0)
  rec.start(500)
  const t0 = ctx.currentTime + 0.05
  src.start(t0)
  await new Promise((resolve) => {
    const tick = () => {
      const t = Math.max(0, ctx.currentTime - t0)
      drawFrame(g, scene, t)
      onProgress(Math.min(1, t / total))
      if (t >= total) { resolve(); return }
      if (document.hidden) setTimeout(tick, 1000 / VIDEO.fps) // keeps going (slower) in a background tab
      else requestAnimationFrame(tick)
    }
    tick()
  })
  rec.stop()
  await stopped
  stream.getTracks().forEach((tr) => tr.stop())
  const mime = rec.mimeType || type || 'video/webm'
  return { blob: new Blob(chunks, { type: mime }), ext: mime.includes('mp4') ? 'mp4' : 'webm' }
}

function drawFrame(g, { card, pictures, durs, starts, total, W, H }, t) {
  const n = durs.length
  let i = 0
  while (i < n - 1 && t >= starts[i] + durs[i]) i++
  const p = Math.min(1, Math.max(0, (t - starts[i]) / durs[i]))
  g.globalAlpha = 1
  g.fillStyle = '#02040c'
  g.fillRect(0, 0, W, H)
  drawPicture(g, pictures[i], W, H, i, p)
  const fadeStart = starts[i] + durs[i] - VIDEO.fade
  if (i < n - 1 && t > fadeStart) { // soft cross-fade into the next scene
    g.globalAlpha = Math.min(1, (t - fadeStart) / VIDEO.fade)
    drawPicture(g, pictures[i + 1], W, H, i + 1, 0)
    g.globalAlpha = 1
  }
  if (i === 0 && t < 3.2) drawTitle(g, card.title, W, H, Math.min(1, t / 0.5) * Math.min(1, (3.2 - t) / 0.6))
  drawSubtitle(g, card.scenes[i].narration, W, H)
  const edge = Math.min(1, t / 0.4, (total - t) / 0.5) // fade in from black and out to black
  if (edge < 1) {
    g.globalAlpha = 1 - Math.max(0, edge)
    g.fillStyle = '#000'
    g.fillRect(0, 0, W, H)
    g.globalAlpha = 1
  }
}

function drawPicture(g, img, W, H, i, p) {
  if (!img) { // no picture: a calm glowing background
    const r = g.createRadialGradient(W / 2, H * 0.42, 0, W / 2, H * 0.42, Math.max(W, H) * 0.7)
    r.addColorStop(0, `hsl(${215 + i * 9}, 70%, 32%)`)
    r.addColorStop(1, '#03060f')
    g.fillStyle = r
    g.fillRect(0, 0, W, H)
    return
  }
  const zoomIn = i % 2 === 0
  const k = Math.max(W / img.width, H / img.height) * (1.04 + VIDEO.zoom * (zoomIn ? p : 1 - p))
  const w = img.width * k, h = img.height * k
  const dx = (i % 3 === 0 ? -1 : i % 3 === 1 ? 1 : 0) * 0.025 * W * (p - 0.5)
  const dy = (i % 2 ? 1 : -1) * 0.015 * H * (p - 0.5)
  g.drawImage(img, (W - w) / 2 + dx, (H - h) / 2 + dy, w, h)
}

function wrap(g, text, max) {
  const lines = []
  let line = ''
  for (const word of text.split(/\s+/)) {
    const tryLine = line ? `${line} ${word}` : word
    if (g.measureText(tryLine).width > max && line) { lines.push(line); line = word } else line = tryLine
  }
  if (line) lines.push(line)
  return lines
}

function drawSubtitle(g, text, W, H) {
  const size = Math.round(W * (W < H ? 0.05 : 0.032))
  g.font = `600 ${size}px Inter, system-ui, -apple-system, "Segoe UI", sans-serif`
  g.textAlign = 'center'
  g.textBaseline = 'middle'
  let lines = wrap(g, text, W * 0.84)
  if (lines.length > 4) lines = [...lines.slice(0, 3), `${lines.slice(3).join(' ').slice(0, 40)}…`]
  const lh = size * 1.3
  const boxH = lines.length * lh + size * 0.9
  const boxW = Math.min(W * 0.92, Math.max(...lines.map((l) => g.measureText(l).width)) + size * 1.4)
  const y = H * (W < H ? 0.8 : 0.84) - boxH / 2
  g.fillStyle = 'rgba(4, 8, 20, 0.58)'
  roundRect(g, (W - boxW) / 2, y, boxW, boxH, size * 0.6)
  g.fill()
  g.fillStyle = '#ffffff'
  lines.forEach((l, k) => g.fillText(l, W / 2, y + size * 0.45 + lh * (k + 0.5)))
}

function drawTitle(g, title, W, H, alpha) {
  if (!title || alpha <= 0) return
  const size = Math.round(W * (W < H ? 0.07 : 0.045))
  g.globalAlpha = alpha
  g.font = `700 ${size}px Inter, system-ui, -apple-system, "Segoe UI", sans-serif`
  g.textAlign = 'center'
  g.textBaseline = 'middle'
  g.shadowColor = 'rgba(0, 0, 0, 0.6)'
  g.shadowBlur = size * 0.5
  g.fillStyle = '#ffffff'
  wrap(g, title, W * 0.86).slice(0, 2).forEach((l, k) => g.fillText(l, W / 2, H * 0.14 + k * size * 1.2))
  g.shadowBlur = 0
  g.globalAlpha = 1
}

function roundRect(g, x, y, w, h, r) {
  g.beginPath()
  g.moveTo(x + r, y)
  g.arcTo(x + w, y, x + w, y + h, r)
  g.arcTo(x + w, y + h, x, y + h, r)
  g.arcTo(x, y + h, x, y, r)
  g.arcTo(x, y, x + w, y, r)
  g.closePath()
}
