import { forwardRef, useEffect, useImperativeHandle, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { t } from './i18n.js'
import Icon from './icons.jsx'
import { clearCanvas, detectInto, loadDetector } from './detect.js'

/**
 * Simon looks: the camera (back or front) or the shared screen, in a small live window. While it is open,
 * every question carries the current picture (typed, spoken in a conversation, or the "Ask Simon" button);
 * a vision model reads it, so Simon can say what he sees. Nothing is recorded: one still picture per question.
 */
const Look = forwardRef(function Look({ onAsk, onClose, busy }, ref) {
  const video = useRef(null)
  const [source, setSource] = useState('camera') // camera | screen
  const [facing, setFacing] = useState('environment') // the back camera first: "what is this?"
  const [error, setError] = useState('')
  const [ready, setReady] = useState(false)
  const overlay = useRef(null)
  const [detect, setDetect] = useState('off') // off | loading | on | error: live object detection (detect.js)
  const [seen, setSeen] = useState([])
  const canScreen = !!navigator.mediaDevices?.getDisplayMedia && !/Android|iPhone|iPad/i.test(navigator.userAgent)

  useEffect(() => {
    let stream = null
    let cancelled = false
    setReady(false)
    setError('')
    ;(async () => {
      try {
        if (!navigator.mediaDevices?.getUserMedia) throw new Error('no camera')
        stream = source === 'screen'
          ? await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false })
          : await navigator.mediaDevices.getUserMedia({ audio: false,
            video: { facingMode: facing, width: { ideal: 1280 }, height: { ideal: 720 } } })
        if (cancelled) { stream.getTracks().forEach((tr) => tr.stop()); return }
        // the browser's own "Stop sharing" button: back to the camera
        stream.getVideoTracks()[0].onended = () => { if (source === 'screen') setSource('camera') }
        video.current.srcObject = stream
        await video.current.play().catch(() => {})
        setReady(true)
      } catch {
        if (cancelled) return
        if (source === 'screen') { setSource('camera'); return } // sharing was cancelled
        setError(t('lookDenied'))
      }
    })()
    return () => { cancelled = true; stream?.getTracks().forEach((tr) => tr.stop()) }
  }, [source, facing])

  useEffect(() => { // live object detection: a few times per second while it is on
    if (detect !== 'on' || !ready) return undefined
    let stop = false
    let timer = 0
    const tick = async () => {
      if (stop) return
      try {
        const v = video.current
        if (v?.videoWidth && overlay.current) {
          const names = await detectInto(await loadDetector(), v, overlay.current, source === 'camera' && facing === 'user')
          if (!stop) setSeen(names)
        }
      } catch { /* one frame failed: try the next */ }
      if (!stop) timer = setTimeout(tick, 350)
    }
    tick()
    return () => { stop = true; clearTimeout(timer); clearCanvas(overlay.current); setSeen([]) }
  }, [detect, ready, source, facing])

  const toggleDetect = async () => {
    if (detect === 'on' || detect === 'loading') { setDetect('off'); return }
    setDetect('loading')
    try { await loadDetector(); setDetect((d) => (d === 'loading' ? 'on' : d)) } catch { setDetect('error') }
  }
  const counts = seen.reduce((m, n) => ({ ...m, [n]: (m[n] || 0) + 1 }), {})

  useImperativeHandle(ref, () => ({
    /** The current picture as a JPEG file (at most 1280 px), or null when nothing is shown. */
    capture: () => new Promise((resolve) => {
      const v = video.current
      if (!v || !v.videoWidth) { resolve(null); return }
      const k = Math.min(1, 1280 / Math.max(v.videoWidth, v.videoHeight))
      const c = document.createElement('canvas')
      c.width = Math.round(v.videoWidth * k)
      c.height = Math.round(v.videoHeight * k)
      c.getContext('2d').drawImage(v, 0, 0, c.width, c.height)
      c.toBlob((b) => resolve(b ? new File([b], source === 'screen' ? 'screen.jpg' : 'camera.jpg', { type: 'image/jpeg' }) : null),
        'image/jpeg', 0.86)
    }),
  }), [source])

  return createPortal(
    <div className="look" role="dialog" aria-label={t('look')}>
      <div className="look-view">
        <video ref={video} muted playsInline className={source === 'camera' && facing === 'user' ? 'mirror' : undefined} />
        {error ? <p className="look-msg">{error}</p> : !ready && <p className="look-msg">{t('lookStarting')}</p>}
        <canvas ref={overlay} className="look-overlay" aria-hidden="true" />
        {ready && <span className="look-live"><i />{t('lookLive')}</span>}
        {detect === 'loading' && <span className="look-objects">{t('detectLoading')}</span>}
        {detect === 'error' && <span className="look-objects">{t('detectFailed')}</span>}
        {detect === 'on' && (
          <span className="look-objects">
            {Object.keys(counts).length ? Object.entries(counts).map(([n, k]) => (k > 1 ? `${n} ×${k}` : n)).join(' · ') : t('detectNone')}
          </span>
        )}
      </div>
      <div className="look-bar">
        {source === 'camera' && (
          <button type="button" className="cbtn" onClick={() => setFacing((f) => (f === 'user' ? 'environment' : 'user'))}
                  aria-label={t('lookFlip')} title={t('lookFlip')}>
            <Icon name="flip" size={20} />
          </button>
        )}
        {canScreen && (
          <button type="button" className="cbtn" onClick={() => setSource((s) => (s === 'screen' ? 'camera' : 'screen'))}
                  aria-label={source === 'screen' ? t('lookCamera') : t('lookScreen')} title={source === 'screen' ? t('lookCamera') : t('lookScreen')}>
            <Icon name={source === 'screen' ? 'camera' : 'monitor'} size={20} />
          </button>
        )}
        <button type="button" className={detect === 'on' || detect === 'loading' ? 'cbtn on' : 'cbtn'} onClick={toggleDetect} disabled={!ready}
                aria-pressed={detect === 'on'} aria-label={t('detect')} title={t('detect')}>
          <Icon name="scan" size={20} />
        </button>
        <button type="button" className="look-ask" onClick={onAsk} disabled={!ready || busy}>
          <Icon name="camera" size={18} /> {t('lookAsk')}
        </button>
        <button type="button" className="cbtn" onClick={onClose} aria-label={t('lookClose')} title={t('lookClose')}>
          <Icon name="x" size={20} />
        </button>
      </div>
    </div>,
    document.body,
  )
})

export default Look
