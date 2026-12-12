import { useEffect, useRef } from 'react'
import { micLevel, voiceLevel } from './voice.js'

/* =============================================================================
 * SIMON'S SPHERE: an exact port of the client's "Sprechende Kristall-Sphäre"
 * (the HTML file), running on Simon's real voice and states.
 *
 * Every layer, number and colour is taken from that file and drawn in the same
 * order: pulse rings, rim glow, light source below, fine rays, the back of the
 * network, the glowing core with its rings and HUD arcs, the inner spheres
 * (speaking), the thinking layers, the front of the network, the dust inside
 * the core, rising sparks and the glitter with its star crosses.
 *
 * Colour, as in the sample and the client's video: blue at rest, without the
 * core. When Simon speaks it turns into the orange "Glut" (fire) style with the
 * full core and its HUD rings (a filtered copy of the drawing fades in over the
 * blue one). After he has finished, the core stays full for 10 s, then half;
 * after GLUT_HOLD seconds in which neither Simon nor the user speaks (and Simon is not thinking) the sphere
 * slowly turns blue again
 * and the core with its HUD fades away (the sample: 30 s, the client: 20 s).
 *
 * Simon's states: speaking = the real voice loudness drives the sphere (as the
 * sample's speech rhythm does); thinking = the sample's thinking layers and
 * more frequent current pulses; listening = a gentle breathing with the
 * user's voice. Swiping rotates the sphere, as in the sample.
 *
 * Only two things differ, both invisible: lines of the same brightness are
 * drawn together (fast enough for phones), and the tiny sphere in the text
 * view uses fewer points.
 * ========================================================================== */

const CX = 500
const BASE_N = 1150 // nodes of the network (sample: 1150)
const GLUT_HOLD = 20 // seconds after speaking until the sphere turns blue again (the client's choice)

function fib(n, withPh = true) {
  const p = []
  for (let i = 0; i < n; i++) {
    const y = 1 - (2 * (i + 0.5)) / n
    const r = Math.sqrt(1 - y * y)
    const a = i * 2.399963
    p.push(withPh ? { x: Math.cos(a) * r, y, z: Math.sin(a) * r, ph: Math.random() * 6.28 } : { x: Math.cos(a) * r, y, z: Math.sin(a) * r })
  }
  return p
}

function links(p, th) {
  const e = []
  for (let i = 0; i < p.length; i++) {
    for (let j = i + 1; j < p.length; j++) {
      const dx = p[i].x - p[j].x, dy = p[i].y - p[j].y, dz = p[i].z - p[j].z
      if (dx * dx + dy * dy + dz * dz < th) e.push(i, j)
    }
  }
  return Uint16Array.from(e)
}

const mk = (n) => { const p = fib(n, false); return { p, e: links(p, 28.3 / n) } }

/** Point counts shrink only for small spheres (the one in the text-mode header). */
const detail = (size) => (size < 130 ? 0.2 : size < 150 ? 0.6 : 1)

function buildModel(size) {
  const k = detail(size)
  const n = Math.round(BASE_N * k)
  const P = fib(n)
  const E = links(P, 0.03 * (BASE_N / n))
  const G = []
  for (let i = 0; i < Math.round(2400 * (k < 0.5 ? 0.15 : k * k)); i++) { // fine glitter dust, close to the rim
    const u = Math.random() * 2 - 1, a = Math.random() * 6.283, r = Math.sqrt(1 - u * u)
    const d = 1 + Math.pow(Math.random(), 2.5) * 0.28
    G.push({ x: Math.cos(a) * r * d, y: u * d, z: Math.sin(a) * r * d, ph: Math.random() * 6.28,
             s: Math.random() < 0.03 ? 2.4 : Math.random() * 0.8 + 0.2, k: Math.random() < 0.25 ? 1 : 0.45 + Math.random() * 0.4 })
  }
  const IS = k < 0.5 ? [] : [ // inner spheres: move out and in while speaking
    { rad: 0.74, n: 150, spd: 0.12, tilt: 0.5, ph: 0, a: 0.35 },
    { rad: 0.52, n: 100, spd: -0.16, tilt: -0.4, ph: 2.1, a: 0.6 },
    { rad: 0.32, n: 60, spd: 0.2, tilt: 0.2, ph: 4.2, a: 0.9 },
  ].map((s) => ({ ...s, ...mk(s.n) }))
  const TH = k < 0.5 ? [] : [ // thinking: lattice layers run slowly from the inside out
    { n: 200, spd: 0.22, tilt: 0.5, ph: 0 }, { n: 150, spd: -0.18, tilt: -0.4, ph: 1.6 },
    { n: 110, spd: 0.26, tilt: 0.9, ph: 3.1 }, { n: 80, spd: -0.3, tilt: 0.15, ph: 4.7 },
  ].map((s) => ({ ...s, ...mk(s.n) }))
  const INN = Array.from({ length: Math.round(260 * k) }, () => { // sparkling dust inside the core
    const u = Math.random() * 2 - 1, a = Math.random() * 6.283, r = Math.sqrt(1 - u * u), d = Math.pow(Math.random(), 0.45) * 0.92
    return { x: Math.cos(a) * r * d, y: u * d, z: Math.sin(a) * r * d, ph: Math.random() * 6.28, s: Math.random() * 1.3, a: 0.4 + Math.random() * 0.6 }
  })
  const EMB = Array.from({ length: Math.round(90 * k) }, () => ({ // rising sparks of the glow
    x: Math.random() * 1.7 - 0.85, v: 0.05 + Math.random() * 0.12, o: Math.random(), s: Math.random(), ph: Math.random() * 6.28,
  }))
  return { k, P, E, G, IS, TH, INN, EMB, NG: new Float32Array(n), PU: [], nextP: 1.2 }
}

function sprite(stops) {
  const c = document.createElement('canvas')
  c.width = c.height = 64
  const s = c.getContext('2d')
  const g = s.createRadialGradient(32, 32, 0, 32, 32, 32)
  for (const [at, col] of stops) g.addColorStop(at, col)
  s.fillStyle = g
  s.fillRect(0, 0, 64, 64)
  return c
}

function rot(p, k, cy, sy, cx, sx) {
  const X = p.x * k, Y = p.y * k, Z = p.z * k
  const X2 = X * cy + Z * sy, Z2 = -X * sy + Z * cy
  return [X2, Y * cx - Z2 * sx, Y * sx + Z2 * cx]
}

const cca = (r, g, b, a) => `rgba(${r},${g},${b},${a})`
const pc = (g, al) => `rgba(${140 + g * 50 | 0},${185 + g * 35 | 0},255,${al})` // a current pulse on a link

export default function Sphere({ state = 'idle' }) {
  const wrapRef = useRef(null)
  const canvasRef = useRef(null)
  const glutRef = useRef(null) // the "Glut" copy: the same drawing through the sample's fire colour filter
  const stateRef = useRef(state)
  const endRef = useRef(-1) // when Simon last stopped speaking (performance.now() seconds)
  if (stateRef.current === 'speaking' && state !== 'speaking') endRef.current = performance.now() / 1000
  stateRef.current = state
  // swiping rotates the sphere: yaw / pitch offsets with a little momentum after letting go
  const spin = useRef({ on: false, moved: 0, lx: 0, ly: 0, vy: 0, vp: 0, yaw: 0, pit: 0 })

  useEffect(() => {
    const c = canvasRef.current
    const x = c.getContext('2d')
    const dc = glutRef.current
    const dx = dc.getContext('2d')
    let glutShown = false
    let W = 1, H = 1, S = 1, dpr = 1, model = null, paint = null
    const sp = sprite([[0, 'rgba(255,255,255,1)'], [0.15, 'rgba(200,220,255,.85)'], [0.45, 'rgba(80,130,255,.2)'], [1, 'rgba(0,0,0,0)']])
    // the back of the network: a deeper, darker colour, so one sees through the sphere
    const spb = sprite([[0, 'rgba(130,170,255,1)'], [0.18, 'rgba(80,125,255,.8)'], [0.5, 'rgba(50,90,255,.22)'], [1, 'rgba(0,0,0,0)']])

    const fit = () => {
      if (!wrapRef.current) return // already removed from the page
      const r = wrapRef.current.getBoundingClientRect()
      dpr = Math.min(window.devicePixelRatio || 1, 2)
      W = Math.max(1, Math.floor(r.width))
      H = Math.max(1, Math.floor(r.height))
      S = Math.min(W, H)
      c.width = Math.round(W * dpr)
      c.height = Math.round(H * dpr)
      c.style.width = `${W}px`
      c.style.height = `${H}px`
      dc.width = c.width
      dc.height = c.height
      dc.style.width = `${W}px`
      dc.style.height = `${H}px`
      const k = detail(S)
      if (!model || model.k !== k) model = buildModel(S)
      paint?.()
    }
    const ro = new ResizeObserver(fit)
    ro.observe(wrapRef.current)
    fit()

    const still = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches
    let amp = 0, sm = 0, vis = 0, tv = 0, fph = 0, lastMs = 0, raf = 0, timer = 0
    let rm = 0, cv = 0 // Glut amount, core amount

    // When the voice does not pass through the analyser (browser voice fallback), syllables are imitated.
    const fakeSyllables = (T) => {
      const word = (T * 2.1) % 1
      if (word > 0.78) return 0
      return (0.55 + 0.45 * Math.abs(Math.sin(T * 15.5))) * 0.31
    }

    const draw = (ms) => {
      const T = still ? 0 : ms / 1000
      const st = stateRef.current
      const speaking = st === 'speaking'
      const thinking = st === 'thinking'
      const { P, E, G, IS, TH, INN, EMB, NG, PU } = model
      const big = S >= 130
      const boost = Math.min(5, Math.max(1, 300 / S)) // keeps dots and lines visible when the sphere is small

      // the voice drives the sphere like the sample's speech rhythm (0 … 0.31)
      let target = 0
      if (speaking) {
        const v = voiceLevel()
        target = v == null ? fakeSyllables(T) : Math.min(0.31, v * 0.5)
      }
      const d = spin.current
      if (!d.on) { d.yaw += d.vy; d.pit += d.vp; d.vy *= 0.95; d.vp *= 0.95; d.pit *= 0.99 }
      d.pit = Math.max(-1.1, Math.min(1.1, d.pit))
      const yawO = d.yaw, pitO = d.pit

      const dt = Math.min(0.5, Math.max(0, ms - lastMs) / 1000)
      const ease = (k) => 1 - Math.pow(1 - k, dt * 60) // the sample's per-frame speeds, the same on slower phones
      fph += Math.min(0.05, Math.max(0, ms - lastMs) / 1000) * (0.5 + amp * 3.5)
      lastMs = ms
      vis += ((speaking ? 1 : 0) - vis) * 0.05
      // once the fire is on it stays while anybody is active: Simon thinking or the user talking to him;
      // only GLUT_HOLD s in which neither of them speaks turn it blue again (the client's wish)
      if (endRef.current >= 0 && (thinking || (st === 'listening' && micLevel() > 0))) endRef.current = performance.now() / 1000
      const endT = endRef.current // when the last activity ended
      { // the sample's sequence: blue without core -> speaking: Glut with full core -> 10 s after the end the core
        // is half -> until GLUT_HOLD s the Glut stays -> slowly back to blue, the core fades away
        const dE = endT >= 0 ? performance.now() / 1000 - endT : -1
        const glutOn = speaking || (dE >= 0 && dE < GLUT_HOLD)
        rm += ((glutOn ? 1 : 0) - rm) * ease(glutOn ? 0.04 : 0.006)
        let ct = 0
        if (speaking) ct = 1
        else if (dE >= 0 && dE < GLUT_HOLD) ct = dE < 10 ? 1 : 0.5
        cv += (ct - cv) * ease(ct > cv ? 0.05 : dE >= GLUT_HOLD ? 0.006 : 0.025)
        if (rm < 0.002) rm = 0
        if (cv < 0.002) cv = 0
      }
      const cm = cv, em = rm
      const fm = Math.pow(Math.max(0, Math.sin(T * 0.43 + Math.sin(T * 0.19) * 2)), 6) * (0.75 + 0.25 * Math.sin(T * 13))
      const fk = 1.05 + 0.1 * Math.sin(T * 6.3) * Math.sin(T * 2.1)
      c.style.filter = `brightness(${fk.toFixed(3)})`
      c.style.opacity = (1 - rm).toFixed(3)
      dc.style.filter = `hue-rotate(${(148 + 22 * fm).toFixed(1)}deg) sepia(${(0.4 * (1 - fm)).toFixed(2)}) saturate(${(2.7 - 0.8 * fm).toFixed(2)}) brightness(${((0.85 + 0.2 * fm) + 0.1 * Math.sin(T * 6.3) * Math.sin(T * 2.1)).toFixed(3)})`
      dc.style.opacity = rm.toFixed(3)
      tv += ((thinking ? 0.45 : 0) - tv) * 0.04
      const rest = st === 'listening' ? 0.07 + 0.03 * Math.sin(T * 2) + Math.min(0.15, micLevel() * 1.5) : 0.05 + 0.03 * Math.sin(T * 1.6)
      sm += ((speaking ? target : thinking ? 0.09 + 0.04 * Math.sin(T * 2.2) : rest) - sm) * 0.5
      amp += (sm - amp) * 0.3

      const def = (p) => amp * 0.14 * (Math.sin(p.x * 2.2 + T * 1.1) + Math.sin(p.y * 2.6 - T * 0.9) + Math.sin(p.z * 2.0 + T * 1.3)) / 3
      const lum = (p) => {
        const v = (Math.sin(p.x * 3.1 + T * 0.5) + Math.sin(p.y * 2.7 - T * 0.4 + 1.3) + Math.sin(p.z * 3.4 + T * 0.35 + 2.1)) / 3
        const f = 0.45 + 1.1 * (v * 0.5 + 0.5)
        return 1 + (f - 1) * (1 + amp * 0.5)
      }

      x.setTransform(dpr, 0, 0, dpr, 0, 0)
      x.globalCompositeOperation = 'source-over'
      x.globalAlpha = 1
      x.clearRect(0, 0, W, H)
      const scale = S / 1000
      x.setTransform(scale * dpr, 0, 0, scale * dpr, ((W - S) / 2) * dpr, ((H - S) / 2) * dpr)

      const R = 290 + amp * 46
      const ry = T * 0.168 + amp * 0.06 + yawO, rx = 0.3 + Math.sin(T * 0.12) * 0.12 + pitO
      const cy = Math.cos(ry), sy = Math.sin(ry), cx = Math.cos(rx), sx = Math.sin(rx)
      x.globalCompositeOperation = 'lighter'

      if (big) { // Tron-like pulse rings: circles move slowly outward, with a bright dot on each ring
        for (let k = 0; k < 6; k++) {
          const f = (T * 0.12 + k / 6) % 1, rr = R * (0.95 + f * 0.75), al = Math.sin(f * Math.PI) * (0.065 + amp * 0.015)
          x.strokeStyle = `rgba(90,150,255,${al})`
          x.lineWidth = (1 + (1 - f) * 1.5) * boost
          x.beginPath(); x.arc(CX, CX, rr, 0, 7); x.stroke()
          const an = T * 0.5 + k * 1.7, px = CX + Math.cos(an) * rr, py = CX + Math.sin(an) * rr, s = 9 * (1 - f * 0.5)
          x.globalAlpha = Math.min(1, al * 3)
          x.drawImage(sp, px - s, py - s, s * 2, s * 2)
          x.globalAlpha = 1
        }
      }

      // soft multi-step glow: almost black inside, bright rim
      const a0 = amp * 0.05, F = R * 1.25
      let g = x.createRadialGradient(CX, CX, 0, CX, CX, F)
      g.addColorStop(0, 'rgba(10,25,90,.03)'); g.addColorStop(0.4, 'rgba(15,35,110,.05)'); g.addColorStop(0.58, 'rgba(25,55,150,.1)')
      g.addColorStop(0.68, `rgba(50,90,210,${0.2 + a0})`); g.addColorStop(0.75, `rgba(90,140,255,${0.4 + a0})`)
      g.addColorStop(0.8, `rgba(150,190,255,${0.62 + a0})`); g.addColorStop(0.86, 'rgba(90,140,255,.2)'); g.addColorStop(0.93, 'rgba(40,80,200,.06)'); g.addColorStop(1, 'rgba(0,0,0,0)')
      x.fillStyle = g
      x.beginPath(); x.arc(CX, CX, F, 0, 7); x.fill()

      // bright light source at the bottom
      const hy = CX + R * 0.97
      g = x.createRadialGradient(CX, hy, 0, CX, hy, R * 0.5)
      g.addColorStop(0, `rgba(255,255,255,${Math.min(1, (0.45 + amp * 0.1) * (1 + em * 0.7))})`); g.addColorStop(0.2, 'rgba(150,190,255,.3)'); g.addColorStop(1, 'rgba(0,0,0,0)')
      x.fillStyle = g
      x.beginPath(); x.arc(CX, hy, R * 0.5, 0, 7); x.fill()
      g = x.createLinearGradient(CX - R * 0.7, hy, CX + R * 0.7, hy)
      g.addColorStop(0, 'rgba(0,0,0,0)'); g.addColorStop(0.5, 'rgba(220,235,255,.5)'); g.addColorStop(1, 'rgba(0,0,0,0)')
      x.fillStyle = g
      x.fillRect(CX - R * 0.7, hy - 0.8, R * 1.4, 1.6)

      if (big) { // fine rays
        x.lineWidth = 0.8
        for (let i = 0; i < 40; i++) {
          const a = i * 0.157 + T * 0.04, L = R * (1.35 + 0.35 * Math.sin(i * 3 + T * 0.5))
          g = x.createLinearGradient(CX, CX, CX + Math.cos(a) * L, CX + Math.sin(a) * L)
          g.addColorStop(0, 'rgba(0,0,0,0)'); g.addColorStop(0.7, `rgba(110,150,255,${0.035 + amp * 0.01})`); g.addColorStop(1, 'rgba(0,0,0,0)')
          x.strokeStyle = g
          x.beginPath(); x.moveTo(CX, CX); x.lineTo(CX + Math.cos(a) * L, CX + Math.sin(a) * L); x.stroke()
        }
      }

      // the network in its current position
      const n = P.length
      const QX = new Float32Array(n), QY = new Float32Array(n), QZ = new Float32Array(n), QB = new Float32Array(n)
      for (let i = 0; i < n; i++) {
        const p = P[i]
        const k = 1 + 0.025 * Math.sin(T * 0.8 + p.ph * 5) + 0.015 * Math.sin(T * 1.7 + p.ph * 2) + def(p)
        const r = rot(p, k, cy, sy, cx, sx)
        QX[i] = CX + r[0] * R; QY[i] = CX + r[1] * R; QZ[i] = r[2]; QB[i] = lum(p)
      }

      // current pulses glide smoothly over the sphere (more often while thinking)
      if (big) {
        if (T > model.nextP && PU.length < (thinking ? 2 : 1)) {
          const a = Math.random() * 6.283, u = Math.random() * 2 - 1, r = Math.sqrt(1 - u * u)
          PU.push({ x: Math.cos(a) * r, y: u, z: Math.sin(a) * r, t0: T })
          model.nextP = T + (thinking ? 1.4 + Math.random() : 4 + Math.random() * 4)
        }
        if (model.nextP - T > 9) model.nextP = T + 1 // after switching tabs
        for (let i = PU.length - 1; i >= 0; i--) if ((T - PU[i].t0) * 0.6 > 4.6 || T < PU[i].t0) PU.splice(i, 1)
        NG.fill(0)
        for (const pu of PU) {
          const f = (T - pu.t0) * 0.6, fade = Math.max(0, 1 - f / 4.2)
          if (fade <= 0) continue
          for (let i = 0; i < n; i++) {
            const q = P[i]
            const dl = f - Math.acos(Math.max(-1, Math.min(1, q.x * pu.x + q.y * pu.y + q.z * pu.z)))
            NG[i] += (dl < 0 ? Math.exp(dl / 0.09) : Math.exp(-dl / 0.55)) * fade * 0.9
          }
        }
        const pf = 1 - 0.5 * vis
        for (let i = 0; i < n; i++) NG[i] = Math.min(1, NG[i]) * pf
      }

      // one half of the network (back or front): links and nodes, as in the sample
      const meshPass = (fr) => {
        const buckets = new Map() // lines of the same colour and brightness are drawn together
        for (let e = 0; e < E.length; e += 2) {
          const i = E[e], j = E[e + 1]
          if ((QZ[i] + QZ[j] >= 0) !== fr) continue
          const limb = 1 - Math.abs((QZ[i] + QZ[j]) / 2)
          const ga = fr && big ? NG[i] : 0, gb = fr && big ? NG[j] : 0
          const edge = Math.min(1, Math.max(0, (Math.hypot((QX[i] + QX[j]) / 2 - CX, (QY[i] + QY[j]) / 2 - CX) / R - 0.5) / 0.25))
          const base = (0.07 + 0.45 * limb * limb * limb) * ((QB[i] + QB[j]) / 2)
            * (fr ? (1 + 0.25 * (1 - vis)) * (1 - 0.3 * vis) : 1 + 0.7 * edge)
          if (ga > 0.015 || gb > 0.015) { // a pulse runs over this link
            const gr = x.createLinearGradient(QX[i], QY[i], QX[j], QY[j])
            gr.addColorStop(0, pc(ga, Math.min(1, base + ga * 0.5))); gr.addColorStop(1, pc(gb, Math.min(1, base + gb * 0.5)))
            x.strokeStyle = gr
            x.lineWidth = (0.7 + Math.max(ga, gb) * 0.5) * boost
            x.beginPath(); x.moveTo(QX[i], QY[i]); x.lineTo(QX[j], QY[j]); x.stroke()
            continue
          }
          const a = Math.min(1, fr ? base + amp * 0.02 : base * 1.4 + amp * 0.02)
          const key = Math.round(a * 40)
          let path = buckets.get(key)
          if (!path) { path = new Path2D(); buckets.set(key, path) }
          path.moveTo(QX[i], QY[i]); path.lineTo(QX[j], QY[j])
        }
        x.lineWidth = 0.7 * boost
        for (const [key, path] of buckets) {
          x.strokeStyle = fr ? `rgba(140,185,255,${key / 40})` : `rgba(70,115,255,${key / 40})`
          x.stroke(path)
        }
        for (let i = 0; i < n; i++) {
          if ((QZ[i] >= 0) !== fr) continue
          const limb = 1 - Math.abs(QZ[i])
          const wq = Math.min(1, Math.max(0, (Math.hypot(QX[i] - CX, QY[i] - CX) / R - 0.5) / 0.25))
          if (!fr && limb < 0.75 && wq < 0.05) continue
          const s = (1.8 + Math.pow(limb, 3) * 6 + amp * 0.8) * boost
          x.globalAlpha = Math.min(1, (0.35 + 0.65 * limb * limb) * QB[i] * (fr ? (1 + 0.25 * (1 - vis)) * (1 - 0.3 * vis) : limb < 0.75 ? 0.7 * wq : 1))
          x.drawImage(fr ? sp : spb, QX[i] - s, QY[i] - s, s * 2, s * 2)
        }
        x.globalAlpha = 1
      }
      meshPass(false)

      if (cm > 0.01 && big) { // the glowing core: nucleus, two fine rings, twelve rays, Jarvis frequency rings and HUD arcs
        const cr = R * (0.98 + 0.05 * Math.sin(T * 1.3) + amp * 0.15)
        const g2 = x.createRadialGradient(CX, CX, 0, CX, CX, cr)
        g2.addColorStop(0, cca(170, 205, 255, 0.75 * cm)); g2.addColorStop(0.1, cca(120, 170, 255, 0.65 * cm))
        g2.addColorStop(0.24, cca(95, 145, 255, 0.4 * cm)); g2.addColorStop(0.55, cca(80, 130, 255, 0.14 * cm)); g2.addColorStop(1, 'rgba(0,0,0,0)')
        if (document.documentElement.dataset.theme !== 'light') { // the dark backdrop of the core (the sample is dark only)
          x.globalCompositeOperation = 'source-over'
          x.fillStyle = `rgba(3,5,16,${0.45 * cm})`
          x.beginPath(); x.arc(CX, CX, R * 0.6, 0, 7); x.fill()
          x.globalCompositeOperation = 'lighter'
        }
        x.fillStyle = g2
        x.beginPath(); x.arc(CX, CX, cr, 0, 7); x.fill()
        x.globalAlpha = 0.8 * cm
        x.drawImage(sp, CX - R * 0.06, CX - R * 0.06, R * 0.12, R * 0.12)
        x.globalAlpha = 1
        x.lineWidth = 0.9
        for (const [rr, a] of [[0.11, 0.3], [0.2, 0.18]]) {
          x.strokeStyle = cca(190, 215, 255, a * cm)
          x.beginPath(); x.arc(CX, CX, R * rr * (1 + amp * 0.3), 0, 7); x.stroke()
        }
        x.lineWidth = 0.7
        x.strokeStyle = cca(190, 215, 255, 0.16 * cm)
        x.beginPath()
        for (let i = 0; i < 12; i++) {
          const th = i * 0.5236 + T * 0.08, co = Math.cos(th), si = Math.sin(th), L = R * (0.22 + 0.05 * Math.sin(i * 3 + T))
          x.moveTo(CX + co * R * 0.07, CX + si * R * 0.07); x.lineTo(CX + co * L, CX + si * L)
        }
        x.stroke()
        const lv = 0.14 + amp * 2.3, al = cm * 0.2 * (0.75 + 0.25 * Math.min(1, amp * 2))
        const ring = (rad, cnt, sv, k, w, col) => {
          x.beginPath()
          for (let i = 0; i < cnt; i++) {
            const th = (i / cnt) * 6.2832 + fph * sv, m = Math.min(i, cnt - i)
            const v = Math.pow(0.5 + 0.5 * Math.sin(m * k + fph * 3.1 * Math.sign(sv) + Math.sin(m * 0.37 - fph * 1.7) * 2), 1.6)
            const len = R * (0.02 + 0.11 * lv * v), co = Math.cos(th), si = Math.sin(th)
            x.moveTo(CX + co * rad, CX + si * rad); x.lineTo(CX + co * (rad + len), CX + si * (rad + len))
          }
          x.strokeStyle = col
          x.lineWidth = w + 2.5; x.globalAlpha = al * 0.12; x.stroke()
          x.lineWidth = w * 1.4; x.globalAlpha = al; x.stroke()
          x.globalAlpha = 1
        }
        ring(R * 0.34, 84, 0.35, 0.5, 1.1, cca(190, 215, 255, 1))
        ring(R * 0.5, 120, -0.22, 0.33, 0.9, cca(160, 195, 255, 1))
        ring(R * 0.66, 160, 0.14, 0.27, 0.8, cca(140, 185, 255, 1))
        for (const [rad, sv, cnt] of [[R * 0.42, 0.5, 3], [R * 0.58, -0.35, 4]]) {
          for (let k = 0; k < cnt; k++) {
            const st0 = fph * sv + (k * 6.2832) / cnt, ln = 0.45 + 0.25 * Math.sin(fph * 0.8 + k * 2 + rad)
            x.strokeStyle = cca(190, 215, 255, 1)
            x.lineWidth = 1.3
            x.globalAlpha = al * 0.7
            x.beginPath(); x.arc(CX, CX, rad, st0, st0 + ln); x.stroke()
            x.globalAlpha = al
            for (const an of [st0, st0 + ln]) { const z = 6; x.drawImage(sp, CX + Math.cos(an) * rad - z, CX + Math.sin(an) * rad - z, z * 2, z * 2) }
            x.globalAlpha = 1
          }
        }
      }

      if (vis > 0.01) { // inner spheres (speaking)
        for (const s of IS) {
          const rs = R * s.rad * (0.8 + 0.2 * vis + 0.03 * Math.sin(T * 0.8 + s.ph) + sm * 0.45)
          const iy = T * s.spd * 0.6 + yawO, ix = s.tilt + Math.sin(T * 0.3 + s.ph) * 0.2 + pitO
          const icy = Math.cos(iy), isy = Math.sin(iy), icx = Math.cos(ix), isx = Math.sin(ix)
          const Q = s.p.map((p) => { const r = rot(p, 1 + def(p) * 0.25, icy, isy, icx, isx); return [CX + r[0] * rs, CX + r[1] * rs, r[2]] })
          x.lineWidth = 0.6 * boost
          for (let e = 0; e < s.e.length; e += 2) {
            const a = Q[s.e[e]], b = Q[s.e[e + 1]], limb = 1 - Math.abs((a[2] + b[2]) / 2)
            x.strokeStyle = `rgba(180,215,255,${vis * s.a * 0.12 * (0.07 + 0.24 * limb * limb + amp * 0.12)})`
            x.beginPath(); x.moveTo(a[0], a[1]); x.lineTo(b[0], b[1]); x.stroke()
          }
          for (const q of Q) {
            const limb = 1 - Math.abs(q[2]), sz = (1.5 + limb * limb * 3.5 + amp * 0.8) * boost
            x.globalAlpha = Math.min(1, vis * s.a * 0.12 * (0.3 + 0.6 * limb * limb + amp * 0.25))
            x.drawImage(sp, q[0] - sz, q[1] - sz, sz * 2, sz * 2)
          }
          x.globalAlpha = 1
        }
      }

      if (tv > 0.01) { // thinking: lattice layers run slowly from the inside out (like the tesseract)
        TH.forEach((s, j) => {
          const f = (T * 0.13 + j / 4) % 1, a = Math.pow(Math.sin(Math.PI * f), 1.2), rs = R * (0.2 + 0.8 * f) * (1 + sm * 0.3)
          const iy = T * s.spd * 0.6 + yawO, ix = s.tilt + Math.sin(T * 0.3 + s.ph) * 0.2 + pitO
          const icy = Math.cos(iy), isy = Math.sin(iy), icx = Math.cos(ix), isx = Math.sin(ix)
          const Q = s.p.map((p) => { const r = rot(p, 1 + def(p) * 0.25, icy, isy, icx, isx); return [CX + r[0] * rs, CX + r[1] * rs, r[2]] })
          x.lineWidth = 0.6 * boost
          for (let e = 0; e < s.e.length; e += 2) {
            const A = Q[s.e[e]], D = Q[s.e[e + 1]], limb = 1 - Math.abs((A[2] + D[2]) / 2)
            x.strokeStyle = `rgba(180,215,255,${tv * a * (0.12 + 0.3 * limb * limb + amp * 0.12)})`
            x.beginPath(); x.moveTo(A[0], A[1]); x.lineTo(D[0], D[1]); x.stroke()
          }
          for (const q of Q) {
            const limb = 1 - Math.abs(q[2]), sz = (1.4 + limb * limb * 3 + amp * 0.8) * boost
            x.globalAlpha = Math.min(1, tv * a * (0.25 + 0.6 * limb * limb + amp * 0.2))
            x.drawImage(sp, q[0] - sz, q[1] - sz, sz * 2, sz * 2)
          }
          x.globalAlpha = 1
        })
      }

      meshPass(true)

      if (cm > 0.01) { // sparkling dust inside the core
        for (const q of INN) {
          const r = rot(q, 1 + def(q) * 0.5, cy, sy, cx, sx), tw = 0.5 + 0.5 * Math.sin(T * 2.4 + q.ph), s = (0.8 + q.s * 2.2) * (0.6 + tw * 0.7) * boost
          x.globalAlpha = Math.min(1, cm * (0.25 + 0.75 * tw) * q.a)
          x.drawImage(sp, CX + r[0] * R - s, CX + r[1] * R - s, s * 2, s * 2)
        }
        x.globalAlpha = 1
      }
      if (em > 0.01) { // rising sparks of the glow
        for (const e of EMB) {
          const f = (T * e.v + e.o) % 1, X = CX + (e.x + Math.sin(T * 1.3 + e.ph) * 0.04) * R, Y = CX + (0.95 - f * 2.05) * R, z = (1 + e.s * 2.4) * boost
          x.globalAlpha = Math.min(1, Math.sin(f * Math.PI) * 0.85 * em)
          x.drawImage(sp, X - z, Y - z, z * 2, z * 2)
        }
        x.globalAlpha = 1
      }

      // glitter: soft points, and on the bright ones fine star crosses like in a photograph (front only)
      x.lineWidth = 0.6
      x.strokeStyle = 'rgb(220,235,255)'
      for (const q of G) {
        const r = rot(q, 1 + def(q), cy, sy, cx, sx)
        if (r[2] < 0 && Math.hypot(r[0], r[1]) < 1) continue // the back: no dust inside the sphere
        const X = CX + r[0] * R, Y = CX + r[1] * R, tw = 0.5 + 0.5 * Math.sin(T * 3 + q.ph), limb = 1 - Math.abs(r[2])
        const s = ((1 + q.s * 2.6) * (0.5 + tw * 0.8) * (0.5 + limb * 0.7) + amp * 0.4) * boost
        x.globalAlpha = Math.min(1, (0.3 + 0.7 * limb * limb) * (0.35 + 0.65 * tw) * lum(q))
        x.drawImage(sp, X - s, Y - s, s * 2, s * 2)
        if (q.s > 2 && tw > 0.6 && r[2] >= 0 && Math.hypot(r[0], r[1]) > 0.05 + (0.35 * q.ph) / 6.2832) {
          const L = s * 3 * q.k
          x.globalAlpha = 0.6 * tw * (0.3 + limb)
          x.beginPath(); x.moveTo(X - L, Y); x.lineTo(X + L, Y); x.moveTo(X, Y - L); x.lineTo(X, Y + L); x.stroke()
        }
      }
      x.globalAlpha = 1
      x.globalCompositeOperation = 'source-over'
      if (rm > 0.003) { // the Glut copy follows the drawing
        dx.setTransform(1, 0, 0, 1, 0, 0)
        dx.clearRect(0, 0, dc.width, dc.height)
        dx.drawImage(c, 0, 0)
        glutShown = true
      } else if (glutShown) {
        dx.setTransform(1, 0, 0, 1, 0, 0)
        dx.clearRect(0, 0, dc.width, dc.height)
        glutShown = false
      }
    }

    paint = () => draw(performance.now())
    paint()
    const loop = (ms) => { draw(ms); raf = requestAnimationFrame(loop) }
    if (still) {
      const tick = () => { draw(performance.now()); timer = setTimeout(tick, 250) }
      tick()
    } else raf = requestAnimationFrame(loop)

    return () => {
      cancelAnimationFrame(raf)
      clearTimeout(timer)
      ro.disconnect()
    }
  }, [])

  const down = (e) => {
    const d = spin.current
    Object.assign(d, { on: true, moved: 0, lx: e.clientX, ly: e.clientY, vy: 0, vp: 0 })
    try { e.currentTarget.setPointerCapture(e.pointerId) } catch { /* not supported */ }
  }
  const move = (e) => {
    const d = spin.current
    if (!d.on) return
    const dx = e.clientX - d.lx, dy = e.clientY - d.ly
    d.lx = e.clientX; d.ly = e.clientY
    d.moved += Math.abs(dx) + Math.abs(dy)
    d.yaw += dx * 0.012; d.pit += dy * 0.01; d.vy = dx * 0.012; d.vp = dy * 0.01
  }
  const up = () => { spin.current.on = false }
  // a swipe only turns the sphere; a tap still starts or ends the conversation
  const click = (e) => { if (spin.current.moved > 8) { e.stopPropagation(); e.preventDefault() } }

  return (
    <span ref={wrapRef} className={`reactor reactor-${state}`} onPointerDown={down} onPointerMove={move}
          onPointerUp={up} onPointerCancel={up} onClickCapture={click}>
      <canvas ref={canvasRef} aria-hidden="true" />
      <canvas ref={glutRef} aria-hidden="true" style={{ pointerEvents: 'none', opacity: 0 }} />
    </span>
  )
}
