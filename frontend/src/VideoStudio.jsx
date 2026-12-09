import { useEffect, useState } from 'react'
import { startVideo, videoJob } from './video.js'
import { t } from './i18n.js'
import Icon from './icons.jsx'
import { DownloadButton } from './controls.jsx'

/**
 * A video Simon planned: the production runs right away for a new one (pictures, voice-over, rendering) and
 * shows its progress; an older one (after reloading) can be made again with one tap. See video.js.
 */
export default function VideoStudio({ card, compact = false }) {
  const [job, setJob] = useState(() => { const j = videoJob(card); return j ? { ...j } : null })
  const [runs, setRuns] = useState(0)
  useEffect(() => {
    let j = videoJob(card)
    if ((!j && card.fresh) || runs) j = startVideo(card)
    if (!j) return undefined
    const on = (state) => setJob(state)
    j.listeners.add(on)
    setJob({ ...j })
    return () => { j.listeners.delete(on) }
  }, [card, runs])
  const make = () => setRuns((r) => r + 1)

  const n = card.scenes.length
  const pct = !job ? 0 : job.state === 'pictures' ? (job.done / n) * 35 : job.state === 'voice' ? 37
    : job.state === 'motion' ? 38 + (job.done / n) * 32 : job.state === 'render' ? 70 + job.progress * 30 : 100
  const label = !job ? '' : job.state === 'pictures' ? t('videoPictures', { i: Math.min(job.done + 1, n), n })
    : job.state === 'voice' ? t('videoVoice') : job.state === 'motion' ? t('videoMotion', { i: Math.min(job.done + 1, n), n })
    : job.state === 'render' ? t('videoRender', { p: Math.round(job.progress * 100) }) : ''
  const file = `${(card.title || 'simon-video').replace(/[^\p{L}\p{N}]+/gu, '-').replace(/^-|-$/g, '').toLowerCase() || 'simon-video'}`
  return (
    <div className={`videocard ${card.format || 'reel'}${compact ? ' compact' : ''}`}>
      <header>
        <Icon name="film" size={18} />
        <b>{card.title}</b>
        <small>{t('videoScenes', { n })}</small>
      </header>
      {job?.state === 'done' ? (
        <>
          {/* show a frame from the first scene instead of the black fade-in */}
          <video src={job.url} controls playsInline preload="metadata" onLoadedMetadata={(e) => { e.target.currentTime = 1.2 }} />
          <DownloadButton className="btn small" url={job.url} name={`${file}.${job.ext}`} size={16} label />
        </>
      ) : job && job.state !== 'error' ? (
        <div className="video-progress">
          <div className="thumbs">
            {card.scenes.map((s, i) => (
              <span key={i} className={job.pictures[i] ? 'ok' : i < job.done ? 'none' : ''}
                    style={job.pictures[i] ? { backgroundImage: `url(${job.pictures[i]})` } : undefined} />
            ))}
          </div>
          <p>{label}</p>
          <div className="bar"><i style={{ width: `${pct}%` }} /></div>
          <small>{t('videoKeepOpen')}</small>
        </div>
      ) : (
        <>
          {job?.state === 'error' && <p className="form-msg bad">{t('videoFailed', { e: job.error })}</p>}
          {!job && <p className="video-script">{card.scenes.map((s) => s.narration).join(' ')}</p>}
          <button className="btn primary" onClick={make}><Icon name="play" size={16} /> {t('videoMake')}</button>
        </>
      )}
    </div>
  )
}
