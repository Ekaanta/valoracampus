// A video of a person who speaks a text, with lip sync - free.
// Simon has made the person's picture (server); here the app records the voice (/api/tts) and sends picture and
// voice to a free lip-sync service on Hugging Face (Wav2Lip on free GPU time), straight from the browser: a
// server request may only take 60 s, a lip-synced minute takes longer. Long texts are made in parts (each up to
// about 40 seconds), played one after the other; every finished part is kept in My files.
import { useEffect, useRef, useState } from 'react'
import { api, getToken } from './api.js'
import { t } from './i18n.js'
import Icon from './icons.jsx'
import { DownloadButton } from './controls.jsx'

const SPACES = ['https://pragnakalp-wav2lip-zerogpu.hf.space'] // free lip-sync services, tried in turn
const PART_CHARS = 560 // about 40 seconds of speech per part
const jobs = new Map() // card id -> job (survives re-renders and switching views)

/** The script cut into parts at sentence ends. */
function parts(script) {
  const sentences = script.match(/[^.!?]+[.!?]+["')\]]*\s*|[^.!?]+$/g) || [script]
  const out = []
  let cur = ''
  for (const s of sentences) {
    if (cur && (cur + s).length > PART_CHARS) { out.push(cur.trim()); cur = '' }
    cur += s
  }
  if (cur.trim()) out.push(cur.trim())
  return out
}

async function lipSync(root, picture, voice) {
  // the API's address depends on the service's Gradio version (4.x: none, 5.x: /gradio_api)
  const cfg = await (await fetch(`${root}/config`)).json()
  const base = root + (cfg.api_prefix || '')
  const form = new FormData()
  form.append('files', picture, 'person.jpg')
  form.append('files', voice, 'voice.mp3')
  const up = await fetch(`${base}/upload`, { method: 'POST', body: form })
  if (!up.ok) throw new Error(`upload ${up.status}`)
  const [img, aud] = await up.json()
  const file = (path) => ({ path, meta: { _type: 'gradio.FileData' } })
  const start = await fetch(`${base}/call/run_infrence`, {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ data: [file(img), file(aud)] }),
  })
  if (!start.ok) throw new Error(`start ${start.status}`)
  const { event_id: id } = await start.json()
  const text = await (await fetch(`${base}/call/run_infrence/${id}`)).text() // waits until the video is ready
  const done = text.match(/event: complete\s*\ndata: (.*)/)
  if (!done) {
    const err = text.match(/event: error\s*\ndata: (.*)/)?.[1] || ''
    const e = new Error(err.includes('quota') ? 'quota' : `failed ${err.slice(0, 120)}`)
    throw e
  }
  const out = JSON.parse(done[1])[0]
  const path = out?.video?.path || out?.path
  if (!path) throw new Error('no video')
  let res = await fetch(`${base}/file=${path}`)
  if (!res.ok && (out?.video?.url || out?.url)) res = await fetch(out?.video?.url || out?.url)
  if (!res.ok) throw new Error(`download ${res.status}`)
  return res.blob()
}

function startJob(card) {
  if (jobs.has(card.id)) return jobs.get(card.id)
  const job = { parts: parts(card.script).map((text) => ({ text, state: 'waiting', url: null })), error: null, listeners: new Set() }
  const update = () => job.listeners.forEach((fn) => fn({ ...job, parts: [...job.parts] }))
  jobs.set(card.id, job)
  ;(async () => {
    const auth = { Authorization: `Bearer ${getToken() || ''}` }
    let picture
    try { picture = await (await fetch(card.picture)).blob() } catch { job.error = 'failed'; update(); return }
    for (let i = 0; i < job.parts.length; i++) {
      const part = job.parts[i]
      part.state = 'voice'; update()
      try {
        const tts = await fetch('/api/tts', { method: 'POST', headers: { ...auth, 'Content-Type': 'application/json' },
          body: JSON.stringify({ text: part.text, voice: card.voice, lang: card.lang }) })
        if (!tts.ok) throw new Error(`voice ${tts.status}`)
        const voice = await tts.blob()
        part.state = 'sync'; update()
        let video = null
        let lastErr = null
        for (const base of SPACES) {
          try { video = await lipSync(base, picture, voice); break } catch (x) { lastErr = x }
        }
        if (!video) throw lastErr || new Error('no service')
        part.url = URL.createObjectURL(video)
        part.state = 'done'; update()
        const form = new FormData() // kept in My files
        form.append('file', video, `${card.title || 'video'}-${i + 1}.mp4`)
        form.append('name', `${card.title || 'Video'} (${i + 1}/${job.parts.length})`)
        fetch('/api/media/upload', { method: 'POST', headers: auth, body: form })
          .then((r) => r.json()).then((r) => { if (r.url) { part.saved = r.url; update() } }).catch(() => {})
      } catch (x) {
        part.state = 'failed'
        job.error = x.message === 'quota' ? 'quota' : 'failed'
        update()
        return
      }
    }
  })()
  return job
}

/** With a HeyGen key on the server the card asks first: HeyGen (paid, with the price) or the free service. */
export default function TalkCard({ card }) {
  const [free, setFree] = useState(() => !card.heygen_usd || jobs.has(card.id))
  return free ? <FreeTalk card={card} /> : <HeyGenTalk card={card} onFree={() => setFree(true)} />
}

const HG_ERRORS = { credit: 'hgCredit', key: 'hgKey', limit: 'hgLimit' }

function HeyGenTalk({ card, onFree }) {
  const [st, setSt] = useState({ state: 'loading' }) // loading | none | working | done | failed
  useEffect(() => { // a video already made (or being made) for this card, also after reopening the app
    let on = true
    api(`/talk/heygen/${card.id}`).then((r) => on && setSt(r)).catch(() => on && setSt({ state: 'none' }))
    return () => { on = false }
  }, [card.id])
  useEffect(() => {
    if (st.state !== 'working') return undefined
    let on = true
    let timer
    const ask = async () => {
      const r = await api(`/talk/heygen/${card.id}`).catch(() => null) // offline for a moment: ask again
      if (!on) return
      if (r && r.state !== 'working') setSt(r)
      else timer = setTimeout(ask, 8000)
    }
    timer = setTimeout(ask, 8000)
    return () => { on = false; clearTimeout(timer) }
  }, [st.state, card.id])
  const start = async () => {
    setSt({ state: 'working' })
    try {
      setSt(await api('/talk/heygen', { method: 'POST', body: { card_id: card.id, picture: card.picture,
        script: card.script, lang: card.lang, gender: card.gender, title: card.title } }))
    } catch (x) { setSt({ state: 'failed', error: x.message }) }
  }
  const choose = st.state === 'none' || st.state === 'failed'
  return (
    <div className="talkcard">
      <div className="talk-head"><Icon name="film" size={16} /><b className="grow">{card.title}</b></div>
      {st.state === 'done' ? <video src={st.url} controls playsInline /> : (
        <div className="talk-wait" style={{ backgroundImage: `url(${card.picture})` }}>
          {!choose && <span>{t(st.state === 'working' ? 'hgWorking' : 'talkStart')}</span>}
        </div>
      )}
      {st.state === 'failed' && <p className="talk-error">{t(HG_ERRORS[st.error] || 'hgFailed')}</p>}
      {choose && (
        <div className="talk-choice">
          <button type="button" className="btn primary" onClick={start}>{t('hgMake', { usd: card.heygen_usd.toFixed(2) })}</button>
          <button type="button" className="btn" onClick={onFree}>{t('hgFree')}</button>
        </div>
      )}
      {st.state === 'done' && <DownloadButton url={st.url} name={`${card.title || 'video'}.mp4`} label size={14} className="btn small" />}
    </div>
  )
}

function FreeTalk({ card }) {
  const [job, setJob] = useState(() => { const j = jobs.get(card.id); return j ? { ...j, parts: [...j.parts] } : null })
  const [playing, setPlaying] = useState(0)
  const player = useRef(null)
  useEffect(() => {
    const j = startJob(card)
    const fn = (state) => setJob(state)
    j.listeners.add(fn)
    setJob({ ...j, parts: [...j.parts] })
    return () => { j.listeners.delete(fn) }
  }, [card])
  if (!job) return null
  const done = job.parts.filter((p) => p.state === 'done').length
  const total = job.parts.length
  const current = job.parts[playing]
  const working = job.parts.find((p) => p.state === 'voice' || p.state === 'sync')
  return (
    <div className="talkcard">
      <div className="talk-head">
        <Icon name="film" size={16} /><b className="grow">{card.title}</b>
        {total > 1 && <small>{t('talkPart', { n: Math.min(playing + 1, total), total })}</small>}
      </div>
      {current?.url ? (
        <video ref={player} key={current.url} src={current.url} controls playsInline autoPlay={playing > 0}
               onEnded={() => { if (job.parts[playing + 1]?.url) setPlaying(playing + 1) }} />
      ) : (
        <div className="talk-wait" style={{ backgroundImage: `url(${card.picture})` }}>
          <span>{job.error ? '' : working ? t(working.state === 'voice' ? 'talkVoice' : 'talkSync', { n: job.parts.indexOf(working) + 1, total }) : t('talkStart')}</span>
        </div>
      )}
      <div className="talk-bar"><i style={{ width: `${Math.round((done / total) * 100)}%` }} /></div>
      {job.error && <p className="talk-error">{t(job.error === 'quota' ? 'talkQuota' : 'talkFailed')}</p>}
      {done > 0 && (
        <div className="talk-parts">
          {job.parts.map((p, i) => (p.url ? (
            <button key={i} type="button" className={i === playing ? 'on' : ''} onClick={() => setPlaying(i)}>{i + 1}</button>
          ) : null))}
          <span className="grow" />
          {current?.url && <DownloadButton url={current.saved || current.url} name={`${card.title || 'video'}-${playing + 1}.mp4`} label size={14} className="btn small" />}
        </div>
      )}
    </div>
  )
}
