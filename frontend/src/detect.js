/* Live object detection in the camera window: COCO-SSD (TensorFlow.js) runs free in the browser, on the
 * device itself; nothing leaves it. It knows 80 everyday things (people, cars, cups, phones, dogs ...).
 * The library and the model (about 5 MB) load only the first time detection is switched on. */
const TFJS = 'https://cdn.jsdelivr.net/npm/@tensorflow/tfjs@4.22.0/dist/tf.min.js'
const COCO = 'https://cdn.jsdelivr.net/npm/@tensorflow-models/coco-ssd@2.2.3/dist/coco-ssd.min.js'

let model = null

function script(src) {
  return new Promise((resolve, reject) => {
    if (document.querySelector(`script[src="${src}"]`)?.dataset.ready) { resolve(); return }
    const s = document.createElement('script')
    s.src = src
    s.crossOrigin = 'anonymous'
    s.onload = () => { s.dataset.ready = '1'; resolve() }
    s.onerror = () => reject(new Error(`could not load ${src}`))
    document.head.appendChild(s)
  })
}

/** The detection model (loaded once). */
export function loadDetector() {
  if (!model) {
    model = (async () => {
      if (!window.tf) await script(TFJS)
      if (!window.cocoSsd) await script(COCO)
      return window.cocoSsd.load({ base: 'lite_mobilenet_v2' })
    })()
    model.catch(() => { model = null }) // a failed load can be tried again
  }
  return model
}

/**
 * Draws boxes and names of the detected things over the video (which is shown with object-fit: cover,
 * mirrored for the front camera). Returns the list of names.
 */
export async function detectInto(detector, video, canvas, mirror) {
  const found = await detector.detect(video, 12, 0.5)
  const w = canvas.clientWidth
  const h = canvas.clientHeight
  const dpr = window.devicePixelRatio || 1
  if (canvas.width !== Math.round(w * dpr)) { canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr) }
  const g = canvas.getContext('2d')
  g.setTransform(dpr, 0, 0, dpr, 0, 0)
  g.clearRect(0, 0, w, h)
  const k = Math.max(w / video.videoWidth, h / video.videoHeight)
  const ox = (w - video.videoWidth * k) / 2
  const oy = (h - video.videoHeight * k) / 2
  const accent = getComputedStyle(document.documentElement).getPropertyValue('--accent').trim() || '#FFB547'
  g.lineWidth = 2
  g.font = '600 12px Inter, system-ui, sans-serif'
  for (const p of found) {
    let [x, y, bw, bh] = p.bbox
    x = ox + x * k
    y = oy + y * k
    bw *= k
    bh *= k
    if (mirror) x = w - x - bw
    g.strokeStyle = accent
    g.strokeRect(x, y, bw, bh)
    const label = `${p.class} ${Math.round(p.score * 100)}%`
    const tw = g.measureText(label).width + 10
    g.fillStyle = accent
    g.fillRect(x, Math.max(0, y - 18), tw, 18)
    g.fillStyle = '#000'
    g.fillText(label, x + 5, Math.max(0, y - 18) + 13)
  }
  return found.map((p) => p.class)
}

export function clearCanvas(canvas) {
  canvas?.getContext('2d')?.clearRect(0, 0, canvas.width, canvas.height)
}
