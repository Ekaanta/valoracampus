// Full-size views: opened from the tab bar (phone, tablet) or from a wing panel's expand button (desktop).
import { useEffect, useState } from 'react'
import { api, getToken, setToken } from './api.js'
import { Brain, CATS, Feed, Panel, ProviderList, Sessions, Telemetry, activityText, relDate } from './hud.jsx'
import { currentLang, locale, plural, speechLang, t } from './i18n.js'
import Icon from './icons.jsx'
import { DownloadButton, PasswordInput, ZoomImage } from './controls.jsx'
import { useTheme } from './theme.js'
import { setVoicePrefs, speak, stopSpeaking, talkOverOn, unlockAudio, voicePrefs } from './voice.js'
import { WikiSection } from './wiki.jsx'

function ViewHead({ title, code, children, onBack }) {
  return (
    <header className="view-head">
      {onBack && (
        <button className="back" onClick={onBack}><Icon name="back" size={16} /> {t('back')}</button>
      )}
      <p className="eyebrow">{code}</p>
      <h2 className="view-title">{title}</h2>
      {children && <p className="view-sub">{children}</p>}
    </header>
  )
}

const CatOptions = () => CATS.map((c) => <option key={c} value={c}>{t(`cat_${c}`)}</option>)

export function MemoryPanel({ onBack, onChanged }) {
  const [items, setItems] = useState([])
  const [all, setAll] = useState([])
  const [q, setQ] = useState('')
  const [draft, setDraft] = useState({ content: '', category: 'profile' })
  const [editing, setEditing] = useState(null)
  const [tab, setTab] = useState(() => { try { return localStorage.getItem('simon_mem_tab') || 'wiki' } catch { return 'wiki' } })
  const pick = (k) => { setTab(k); try { localStorage.setItem('simon_mem_tab', k) } catch { /* private mode */ } }

  const load = () => api(`/memories?q=${encodeURIComponent(q)}`).then((rows) => {
    setItems(rows)
    if (!q) setAll(rows) // the graph always shows everything
  }).catch(() => {})
  useEffect(() => { load() }, [q]) // eslint-disable-line react-hooks/exhaustive-deps
  const changed = () => { load(); onChanged?.() }

  const add = async (e) => {
    e.preventDefault()
    if (!draft.content.trim()) return
    await api('/memories', { method: 'POST', body: draft })
    setDraft({ ...draft, content: '' })
    changed()
  }
  const save = async () => {
    await api(`/memories/${editing.id}`, { method: 'PUT', body: { content: editing.content, category: editing.category } })
    setEditing(null)
    changed()
  }
  const remove = async (id) => {
    if (!confirm(t('delMem'))) return
    await api(`/memories/${id}`, { method: 'DELETE' })
    changed()
  }

  return (
    <div className="view">
      <ViewHead title={t('memTitle')} code={t('memCode')} onBack={onBack}>{t('memSub')}</ViewHead>
      <div className="seg mem-tabs" role="tablist" aria-label={t('memTitle')}>
        <button role="tab" aria-selected={tab === 'wiki'} className={tab === 'wiki' ? 'on' : ''} onClick={() => pick('wiki')}>
          <Icon name="memory" size={18} /><span>{t('wTab')}</span>
        </button>
        <button role="tab" aria-selected={tab === 'facts'} className={tab === 'facts' ? 'on' : ''} onClick={() => pick('facts')}>
          <Icon name="user" size={18} /><span>{t('wFactsTab')}</span>
        </button>
      </div>
      {tab === 'wiki' ? <WikiSection onChanged={onChanged} /> : <>
      <Panel title={t('graph')} meta={plural('mem', all.length)} className="brain-panel">
        <Brain memories={all} onPick={(m) => setEditing(m)} />
      </Panel>
      <div className="field-search">
        <Icon name="search" size={18} />
        <input placeholder={t('searchMem')} value={q} onChange={(e) => setQ(e.target.value)} aria-label={t('searchMem')} />
      </div>
      <form className="add-row" onSubmit={add}>
        <input placeholder={t('newMem')} value={draft.content}
               onChange={(e) => setDraft({ ...draft, content: e.target.value })} aria-label={t('newMemAria')} />
        <select value={draft.category} onChange={(e) => setDraft({ ...draft, category: e.target.value })} aria-label={t('category')}>
          <CatOptions />
        </select>
        <button className="btn primary" disabled={!draft.content.trim()}>{t('store')}</button>
      </form>
      <ul className="rows">
        {items.map((m) => (
          <li key={m.id} className="row">
            {editing?.id === m.id ? (
              <div className="edit-row">
                <input value={editing.content} onChange={(e) => setEditing({ ...editing, content: e.target.value })} aria-label={t('memText')} autoFocus />
                <select value={editing.category} onChange={(e) => setEditing({ ...editing, category: e.target.value })} aria-label={t('category')}>
                  <CatOptions />
                </select>
                <button className="btn primary small" onClick={save}>{t('save')}</button>
                <button className="btn ghost small" onClick={() => setEditing(null)}>{t('cancel')}</button>
              </div>
            ) : (
              <>
                <span className={`tag cat-${m.category}`}>{t(`cat_${m.category}`)}</span>
                <span className="row-text">{m.content}</span>
                <span className="row-meta">{m.source === 'auto' ? t('srcAuto') : t('srcUser')}</span>
                <span className="row-actions">
                  <button className="icon-btn" onClick={() => setEditing(m)} aria-label={t('edit')}><Icon name="edit" size={18} /></button>
                  <button className="icon-btn danger" onClick={() => remove(m.id)} aria-label={t('delete')}><Icon name="trash" size={18} /></button>
                </span>
              </>
            )}
          </li>
        ))}
        {!items.length && <li className="empty">{q ? t('noMatch') : t('noMem')}</li>}
      </ul>
      </>}
    </div>
  )
}

const fmtSize = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1e3))} KB`)

/** My files: everything Simon made (pictures, video clips) and every file the user attached; download or delete. */
/* ------------------------------------------------------------------ voice (main menu) */
export function VoicePanel({ voices, onBack }) {
  const lang = currentLang()
  const [prefs, setPrefs] = useState(voicePrefs)
  const list = voices?.[lang] || []
  const has = (key) => list.some((v) => v.key === key)
  const voice = has(prefs[lang]) ? prefs[lang] : has(voices?.[`default_${lang}`]) ? voices[`default_${lang}`] : list[0]?.key
  const speeds = voices?.speeds || []
  const speed = speeds.includes(prefs.speed) ? prefs.speed : voices?.default_speed
  const speedNames = [t('speedCalm'), t('speedNormal'), t('speedBrisk')]
  const change = (patch) => { // saved at once, and a short sample in the new voice
    setPrefs(setVoicePrefs(patch))
    stopSpeaking()
    unlockAudio()
    speak(t('voiceSample'), speechLang()).catch(() => {})
  }
  return (
    <div className="view">
      <ViewHead title={t('voiceLabel')} code={t('voiceCode')} onBack={onBack}>{t('voiceSub')}</ViewHead>
      <section className="hud voice-page">
        <p className="vm-title">{t('voiceLabel')}</p>
        {list.length ? (
          <div className="vm-list">
            {list.map((v) => (
              <button type="button" key={v.key} className={v.key === voice ? 'on' : ''} onClick={() => change({ [lang]: v.key })}>
                {v.name}{v.fish ? '' : <small> · {t('standardVoice')}</small>}
              </button>
            ))}
          </div>
        ) : <p className="hud-empty">…</p>}
        <p className="vm-title">{t('speedLabel')}</p>
        <div className="vm-speeds">
          {speeds.map((x, i) => (
            <button type="button" key={x} className={x === speed ? 'on' : ''} onClick={() => change({ speed: x })}>{speedNames[i] || x}</button>
          ))}
        </div>
      </section>
    </div>
  )
}

export function FilesPanel({ onBack }) {
  const [data, setData] = useState(null)
  const [tab, setTab] = useState('media')
  const [q, setQ] = useState('')
  const load = () => api('/library').then(setData).catch(() => setData({ media: [], made: [], files: [] }))
  useEffect(() => { load() }, [])
  const remove = async (path) => {
    if (!confirm(t('fileDelete'))) return
    await api(path, { method: 'DELETE' }).catch(() => {})
    load()
  }
  const when = (d) => new Date(d).toLocaleString(locale(), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })
  const word = q.trim().toLowerCase()
  const media = (data?.media || []).filter((m) => !word || m.prompt.toLowerCase().includes(word))
  const files = (data?.files || []).filter((f) => !word || `${f.name} ${f.preview}`.toLowerCase().includes(word))
  const made = (data?.made || []).filter((f) => !word || `${f.name} ${f.preview}`.toLowerCase().includes(word))
  return (
    <div className="view">
      <ViewHead title={t('filesTitle')} code={t('filesCode')} onBack={onBack}>{t('filesSub')}</ViewHead>
      <div className="files-tabs" role="tablist">
        <button role="tab" aria-selected={tab === 'media'} className={tab === 'media' ? 'on' : ''} onClick={() => setTab('media')}>
          <Icon name="image" size={16} /> {t('filesMedia')} <small>{data?.media.length ?? '…'}</small>
        </button>
        <button role="tab" aria-selected={tab === 'files'} className={tab === 'files' ? 'on' : ''} onClick={() => setTab('files')}>
          <Icon name="file" size={16} /> {t('filesUploaded')} <small>{data ? data.files.length + (data.made?.length || 0) : '…'}</small>
        </button>
      </div>
      <div className="field-search">
        <Icon name="search" size={18} />
        <input placeholder={t('filesSearch')} value={q} onChange={(e) => setQ(e.target.value)} aria-label={t('filesSearch')} />
      </div>
      {!data ? <p className="empty">{t('loading')}</p> : tab === 'media' ? (
        <div className="media-grid">
          {media.map((m) => (
            <figure key={m.key} className="media-item">
              {m.mime.startsWith('video/')
                ? <video src={m.url} controls playsInline preload="metadata" />
                : <ZoomImage className="media-open" src={m.url} alt={m.prompt} lazy />}
              <figcaption>
                <span className="grow" title={m.prompt}>{m.prompt || '—'}<small>{when(m.created_at)} · {fmtSize(m.size)}</small></span>
                <DownloadButton url={m.url} />
                <button className="icon-btn danger" onClick={() => remove(`/library/media/${m.key}`)} aria-label={t('delete')} title={t('delete')}><Icon name="trash" size={18} /></button>
              </figcaption>
            </figure>
          ))}
          {!media.length && <p className="empty">{word ? t('noMatch') : t('filesNoMedia')}</p>}
        </div>
      ) : (
        <ul className="rows">
          {made.map((f) => ( /* files Simon made */
            <li key={f.key} className="row">
              <span className="tag tag-made"><Icon name="file" size={14} /> {f.name.split('.').pop()}</span>
              <span className="row-text"><b>{f.name}</b><small className="file-preview">{f.preview}</small></span>
              <span className="row-meta">{when(f.created_at)} · {fmtSize(f.size)}</span>
              <span className="row-actions">
                <DownloadButton url={f.url} name={f.name} />
                <button className="icon-btn danger" onClick={() => remove(`/library/media/${f.key}`)} aria-label={t('delete')} title={t('delete')}><Icon name="trash" size={18} /></button>
              </span>
            </li>
          ))}
          {files.map((f) => (
            <li key={f.id} className="row">
              <span className="tag"><Icon name={f.kind === 'image' ? 'image' : 'file'} size={14} /> {f.kind}</span>
              <span className="row-text"><b>{f.name}</b><small className="file-preview">{f.preview}</small></span>
              <span className="row-meta">{when(f.created_at)} · {fmtSize(f.size)}</span>
              <span className="row-actions">
                {f.chars > 0 && f.kind !== 'image' && (
                  <DownloadButton url={`/api/library/files/${f.id}/text`} name={`${f.name.replace(/\.[^.]+$/, '')}.txt`} token={getToken()} />
                )}
                <button className="icon-btn danger" onClick={() => remove(`/library/files/${f.id}`)} aria-label={t('delete')} title={t('delete')}><Icon name="trash" size={18} /></button>
              </span>
            </li>
          ))}
          {!files.length && !made.length && <li className="empty">{word ? t('noMatch') : t('filesNoFiles')}</li>}
        </ul>
      )}
    </div>
  )
}

export function ActivityPanel({ onBack }) {
  const [items, setItems] = useState([])
  useEffect(() => {
    const load = () => api('/activity?limit=200').then(setItems).catch(() => {})
    load()
    const timer = setInterval(load, 10000)
    return () => clearInterval(timer)
  }, [])
  return (
    <div className="view">
      <ViewHead title={t('actTitle')} code={t('actCode')} onBack={onBack}>{t('actSub')}</ViewHead>
      <ol className="timeline">
        {items.map((a) => (
          <li key={a.id} className={`k-${a.kind}`}>
            <time>{new Date(a.at).toLocaleString(locale(), { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' })}</time>
            <span className="kind">{t(`k_${a.kind}`) === `k_${a.kind}` ? a.kind : t(`k_${a.kind}`)}</span>
            <span className="row-text">{activityText(a)}</span>
          </li>
        ))}
        {!items.length && <li className="empty">{t('noActivity')}</li>}
      </ol>
    </div>
  )
}

export function SystemsPanel({ onBack, providers, stats }) {
  return (
    <div className="view">
      <ViewHead title={t('sysTitle')} code={t('sysCode')} onBack={onBack}>{t('sysSub')}</ViewHead>
      <Panel title={t('telemetry')}><Telemetry stats={stats} /></Panel>
      <Panel title={t('neuralCore')} meta={plural('model', providers.length)}>
        <ProviderList providers={providers} stats={stats} detailed />
      </Panel>
      <Panel title={t('liveFeed')}><ActivityMini /></Panel>
    </div>
  )
}

function ActivityMini() {
  const [items, setItems] = useState([])
  useEffect(() => { api('/activity?limit=12').then(setItems).catch(() => {}) }, [])
  return <Feed items={items} limit={12} />
}

export function HistoryPanel({ onBack, convs, convId, onOpen, onNew, onChanged }) {
  const [q, setQ] = useState('')
  const [found, setFound] = useState(null) // sessions matching the search (titles and what was said)
  useEffect(() => {
    const words = q.trim()
    if (!words) { setFound(null); return undefined }
    const timer = setTimeout(() => {
      api(`/conversations?q=${encodeURIComponent(words)}`).then(setFound).catch(() => setFound([]))
    }, 250)
    return () => clearTimeout(timer)
  }, [q, convs])
  const remove = async (c) => {
    if (!confirm(t('delSession', { title: c.title }))) return
    await api(`/conversations/${c.id}`, { method: 'DELETE' })
    onChanged?.(c.id)
  }
  const rename = async (id, title) => {
    try { await api(`/conversations/${id}`, { method: 'PATCH', body: { title } }); onChanged?.() } catch (x) { alert(x.message) }
  }
  const list = found ?? convs
  return (
    <div className="view">
      <ViewHead title={t('histTitle')} code={t('histCode')} onBack={onBack}>{t('histSub')}</ViewHead>
      <button className="btn primary wide" onClick={onNew}><Icon name="chatPlus" size={18} /> {t('newSession')}</button>
      <div className="field-search">
        <Icon name="search" size={16} />
        <input type="search" value={q} onChange={(e) => setQ(e.target.value)} placeholder={t('searchSessions')} aria-label={t('searchSessions')} />
      </div>
      {found && !found.length ? <p className="hud-empty">{t('noSessionFound')}</p>
        : <Sessions convs={list} convId={convId} onOpen={onOpen} onDelete={remove} onRename={rename} />}
    </div>
  )
}

/* ------------------------------------------------------------------ account (every user) */
const roleName = (role) => (role === 'admin' ? t('role_admin') : t('role_user'))

/** The user's own name: shown, and editable in place (every user and the administrator). */
function NameEdit({ me, onMe }) {
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState('')
  const [msg, setMsg] = useState(null)
  const [busy, setBusy] = useState(false)
  const start = () => { setName(me?.display_name || ''); setMsg(null); setEditing(true) }
  const save = async (e) => {
    e.preventDefault()
    if (!name.trim()) return setMsg({ bad: true, text: t('nameEmpty') })
    setBusy(true)
    try {
      const fresh = await api('/me', { method: 'PATCH', body: { display_name: name } })
      onMe?.(fresh)
      setEditing(false)
      setMsg({ text: t('nameSaved') })
    } catch (x) { setMsg({ bad: true, text: x.message }) }
    setBusy(false)
  }
  if (editing) {
    return (
      <form className="name-edit" onSubmit={save}>
        <input value={name} onChange={(e) => setName(e.target.value)} maxLength={120} autoFocus aria-label={t('displayName')}
               autoComplete="name" />
        <div className="name-actions">
          <button className="btn primary" disabled={busy || !name.trim()}><Icon name="check" size={18} /> {t('save')}</button>
          <button type="button" className="btn ghost" onClick={() => { setEditing(false); setMsg(null) }}>{t('cancel')}</button>
        </div>
        {msg && <span className={msg.bad ? 'form-msg bad' : 'form-msg'}>{msg.text}</span>}
      </form>
    )
  }
  return (
    <div className="name-show">
      <div className="grow">
        <h3 className="profile-name">{me?.display_name}</h3>
        <p className="profile-user">@{me?.username}</p>
        <span className={me?.role === 'admin' ? 'role-tag admin' : 'role-tag'}>{roleName(me?.role)}</span>
        {msg && <span className={msg.bad ? 'form-msg bad' : 'form-msg'}>{msg.text}</span>}
      </div>
      <button className="btn edit-name" onClick={start} aria-label={t('editName')} title={t('editName')}>
        <Icon name="edit" size={18} /><span>{t('edit')}</span>
      </button>
    </div>
  )
}

export function AccountPanel({ me, onMe, onBack, onAdmin, onFiles }) {
  const [form, setForm] = useState({ current: '', next: '', again: '' })
  const [msg, setMsg] = useState(null)
  const [talkOver, setTalkOver] = useState(talkOverOn)
  const save = async (e) => {
    e.preventDefault()
    if (form.next !== form.again) return setMsg({ bad: true, text: t('pwMismatch') })
    try {
      await api('/auth/password', { method: 'POST', body: { current: form.current, new: form.next } })
      setForm({ current: '', next: '', again: '' })
      setMsg({ text: t('pwChanged') })
    } catch (x) {
      setMsg({ bad: true, text: x.status === 400 ? (form.next.length < 6 ? t('pwShort') : t('pwWrong')) : x.message })
    }
  }
  const logout = () => { setToken(null); location.reload() }
  const [theme, toggleTheme] = useTheme()
  const pickTalkOver = (on) => { setVoicePrefs({ talkOver: on }); setTalkOver(on) }
  return (
    <div className="view">
      <ViewHead title={t('accTitle')} code={t('accCode')} onBack={onBack}>{t('accSub')}</ViewHead>
      <Panel title={t('profile')} className="profile-card">
        <div className="profile-old"><NameEdit me={me} onMe={onMe} /></div>
      </Panel>
      <Panel title={t('filesTitle')}>
        <button className="btn" onClick={onFiles}><Icon name="file" size={15} /> {t('filesOpen')}</button>
      </Panel>
      <Panel title={t('appearance')}>
        <div className="seg-row">
          <button className={theme === 'dark' ? 'btn on' : 'btn'} onClick={() => theme !== 'dark' && toggleTheme()}>{t('darkTheme')}</button>
          <button className={theme === 'light' ? 'btn on' : 'btn'} onClick={() => theme !== 'light' && toggleTheme()}>{t('lightTheme')}</button>
        </div>
      </Panel>
      <Panel title={t('talkOver')}>
        <div className="seg-row">
          <button className={!talkOver ? 'btn on' : 'btn'} onClick={() => pickTalkOver(false)}>{t('offShort')}</button>
          <button className={talkOver ? 'btn on' : 'btn'} onClick={() => pickTalkOver(true)}>{t('onShort')}</button>
        </div>
        <small className="setting-hint">{t('talkOverHint')}</small>
      </Panel>
      <Panel title={t('changePw')}>
        <form className="form-grid" onSubmit={save}>
          <label className="field"><span>{t('currentPw')}</span>
            <PasswordInput autoComplete="current-password" value={form.current} onChange={(e) => setForm({ ...form, current: e.target.value })} /></label>
          <label className="field"><span>{t('newPw')}</span>
            <PasswordInput autoComplete="new-password" value={form.next} onChange={(e) => setForm({ ...form, next: e.target.value })} /></label>
          <label className="field"><span>{t('passwordAgain')}</span>
            <PasswordInput autoComplete="new-password" value={form.again} onChange={(e) => setForm({ ...form, again: e.target.value })} /></label>
          <div className="form-actions">
            <button className="btn primary" disabled={!form.current || !form.next}>{t('save')}</button>
            {msg && <span className={msg.bad ? 'form-msg bad' : 'form-msg'}>{msg.text}</span>}
          </div>
        </form>
      </Panel>
      {me?.role === 'admin' && <button className="btn wide" onClick={onAdmin}><Icon name="gear" size={15} /> {t('openAdmin')}</button>}
      <button className="btn ghost wide" onClick={logout}><Icon name="logout" size={15} /> {t('logout')}</button>
    </div>
  )
}

/* ------------------------------------------------------------------ administration: AI models */
function TestResult({ r }) {
  if (!r) return null
  return <small className={r.busy ? 'test-res' : r.ok ? 'test-res ok' : 'test-res bad'}>
    {r.busy ? t('testing') : r.ok ? t('testOk', { s: r.seconds }) : t('testBad', { e: r.error })}
  </small>
}

function ModelsSection() {
  const [data, setData] = useState(null)
  const [draft, setDraft] = useState(null) // the "add model" form (null: closed)
  const [msg, setMsg] = useState(null)
  const [tests, setTests] = useState({})
  useEffect(() => { api('/admin/models').then(setData).catch(() => {}) }, [])
  if (!data?.models) return null
  const choose = (id) => {
    const p = data.presets.find((x) => x.id === id) || data.presets[0]
    setDraft({ preset: p.id, name: p.name, base_url: p.base_url, model: p.model, api_key: '', first: false, paid: p.free === false, vision: false, key_url: p.key_url, hint: p.hint })
    setTests((s) => ({ ...s, draft: null }))
    setMsg(null)
  }
  const set = (patch) => setDraft({ ...draft, ...patch })
  const change = async (m, body) => {
    try { const r = await api(`/admin/models/${encodeURIComponent(m.key)}`, { method: 'PATCH', body }); setData({ ...data, models: r.models }) } catch (x) { alert(x.status === 400 ? t('keepOne') : x.message) }
  }
  const remove = async (m) => {
    if (!confirm(t('delModel', { name: m.name }))) return
    try { const r = await api(`/admin/models/${encodeURIComponent(m.key)}`, { method: 'DELETE' }); setData({ ...data, models: r.models }) } catch (x) { alert(x.message) }
  }
  const test = async (key, body) => {
    setTests((s) => ({ ...s, [key]: { busy: true } }))
    try { const r = await api('/admin/models/test', { method: 'POST', body }); setTests((s) => ({ ...s, [key]: r })) } catch (x) { setTests((s) => ({ ...s, [key]: { ok: false, error: x.message } })) }
  }
  const add = async (e) => {
    e.preventDefault()
    try {
      const { name, base_url, api_key, model, first, paid, vision } = draft
      const r = await api('/admin/models', { method: 'POST', body: { name, base_url, api_key, model, first, paid, vision } })
      setData({ ...data, models: r.models })
      setDraft(null)
      setMsg({ text: t('modelAdded') })
    } catch (x) {
      setMsg({ bad: true, text: x.status === 409 ? t('nameTaken') : x.message })
    }
  }
  return (
    <Panel title={t('modelsTitle')} meta={data.models.filter((m) => m.enabled).length}>
      <p className="panel-note">{t('modelsSub')}</p>
      <label className="check paid-auto">
        <input type="checkbox" checked={!!data.paid_auto} onChange={async (e) => {
          const on = e.target.checked
          try { await api('/admin/models/options', { method: 'PUT', body: { paid_auto: on } }); setData({ ...data, paid_auto: on }) } catch (x) { alert(x.message) }
        }} />
        <span>{t('paidAuto')}</span>
      </label>
      <ul className="user-list model-list">
        {data.models.map((m) => (
          <li key={m.key} className={m.enabled ? '' : 'off'}>
            <span className="avatar"><Icon name={m.custom ? 'plug' : 'cpu'} size={16} /></span>
            <span className="user-main">
              <b>{m.name}</b>
              <small>{m.model}</small>
              <small>{[m.custom ? t('addedTag') : t('builtIn'), m.custom && m.first && t('firstTag'), m.paid && t('paidTag'), m.vision && t('visionTag'),
                m.key_hint && `${t('f_key')} ${m.key_hint}`, !m.enabled && t('offTag')].filter(Boolean).join(' · ')}</small>
              <TestResult r={tests[m.key]} />
            </span>
            <span className="user-actions">
              <button className="btn small" onClick={() => test(m.key, { key: m.key })}>{t('testModel')}</button>
              {m.custom && <button className="btn small" onClick={() => change(m, { first: !m.first })}>{m.first ? t('useLater') : t('useFirst')}</button>}
              <button className="btn small" onClick={() => change(m, { enabled: !m.enabled })}>{m.enabled ? t('turnOff') : t('turnOn')}</button>
              {m.custom && <button className="icon-btn danger" onClick={() => remove(m)} aria-label={t('delete')} title={t('delete')}><Icon name="trash" size={16} /></button>}
            </span>
          </li>
        ))}
      </ul>
      {draft ? (
        <form className="form-grid new-user" onSubmit={add}>
          <label className="field"><span>{t('f_preset')}</span>
            <select value={draft.preset} onChange={(e) => choose(e.target.value)}>
              {data.presets.map((p) => <option key={p.id} value={p.id}>{p.name || t('customService')}</option>)}
            </select></label>
          <label className="field"><span>{t('f_mname')}</span><input value={draft.name} onChange={(e) => set({ name: e.target.value })} /></label>
          <label className="field wide"><span>{t('f_url')}</span>
            <input value={draft.base_url} placeholder="https://…/v1" autoCapitalize="none" onChange={(e) => set({ base_url: e.target.value })} /></label>
          <label className="field"><span>{t('f_model')}</span>
            <input value={draft.model} placeholder={draft.hint || ''} autoCapitalize="none" onChange={(e) => set({ model: e.target.value })} /></label>
          <label className="field"><span>{t('f_key')}</span>
            <PasswordInput value={draft.api_key} autoComplete="off" onChange={(e) => set({ api_key: e.target.value })} />
            {draft.key_url && <a className="field-link" href={draft.key_url} target="_blank" rel="noreferrer">{t('getKey')}</a>}</label>
          <label className="check wide"><input type="checkbox" checked={draft.first} onChange={(e) => set({ first: e.target.checked })} /><span>{t('f_first')}</span></label>
          <label className="check wide"><input type="checkbox" checked={draft.paid} onChange={(e) => set({ paid: e.target.checked })} /><span>{t('f_paid')}</span></label>
          <label className="check wide"><input type="checkbox" checked={draft.vision} onChange={(e) => set({ vision: e.target.checked })} /><span>{t('f_vision')}</span></label>
          <div className="form-actions">
            <button type="button" className="btn" disabled={!draft.base_url || !draft.model}
                    onClick={() => test('draft', { base_url: draft.base_url, api_key: draft.api_key, model: draft.model })}>{t('testModel')}</button>
            <button className="btn primary" disabled={!draft.name || !draft.base_url || !draft.model}><Icon name="plus" size={16} /> {t('addModel')}</button>
            <button type="button" className="btn ghost" onClick={() => setDraft(null)}>{t('cancel')}</button>
            <TestResult r={tests.draft} />
            {msg && <span className={msg.bad ? 'form-msg bad' : 'form-msg'}>{msg.text}</span>}
          </div>
        </form>
      ) : (
        <div className="form-actions new-user">
          <button className="btn primary" onClick={() => choose(data.presets[0].id)}><Icon name="plus" size={16} /> {t('addModel')}</button>
          {msg && <span className={msg.bad ? 'form-msg bad' : 'form-msg'}>{msg.text}</span>}
        </div>
      )}
    </Panel>
  )
}

/* ------------------------------------------------------------------ administration: voices */
function VoicesSection({ onChanged }) {
  const [added, setAdded] = useState([])
  const [builtin, setBuiltin] = useState([])
  const [draft, setDraft] = useState({ lang: 'de', name: '', fish: '' })
  const [msg, setMsg] = useState(null)
  useEffect(() => { api('/admin/voices').then((r) => { setAdded(r.added); setBuiltin(r.builtin || []) }).catch(() => {}) }, [])
  const hideBuiltin = async (v) => {
    if (!confirm(t('delVoice', { name: v.name }))) return
    try {
      const r = await api(`/admin/voices/${v.key}?lang=${v.lang}`, { method: 'DELETE' })
      setBuiltin(r.builtin || []); onChanged?.()
    } catch (x) { alert(x.message) }
  }
  const restoreBuiltin = async (v) => {
    try {
      const r = await api(`/admin/voices/${v.lang}/${v.key}/restore`, { method: 'POST' })
      setBuiltin(r.builtin || []); onChanged?.()
    } catch (x) { alert(x.message) }
  }
  const add = async (e) => {
    e.preventDefault()
    try {
      const r = await api('/admin/voices', { method: 'POST', body: draft })
      setAdded(r.added)
      setDraft({ ...draft, name: '', fish: '' })
      setMsg({ text: t('voiceAdded') })
      onChanged?.()
    } catch (x) { setMsg({ bad: true, text: x.message }) }
  }
  const remove = async (v) => {
    if (!confirm(t('delVoice', { name: v.name }))) return
    try { const r = await api(`/admin/voices/${v.key}`, { method: 'DELETE' }); setAdded(r.added); onChanged?.() } catch (x) { alert(x.message) }
  }
  return (
    <Panel title={t('voicesTitle')} meta={added.length + builtin.filter((v) => !v.hidden).length}>
      <p className="panel-note">{t('voicesSub')}</p>
      {builtin.length > 0 && (
        <ul className="user-list">
          {builtin.map((v) => (
            <li key={`${v.lang}-${v.key}`} className={v.hidden ? 'voice-hidden' : ''}>
              <span className="avatar"><Icon name="speaker" size={16} /></span>
              <span className="user-main"><b>{v.name}</b><small>{v.lang.toUpperCase()}{v.hidden ? ` · ${t('voiceDeleted')}` : ''}</small></span>
              <span className="user-actions">
                {v.hidden ? (
                  <button className="btn small ghost" onClick={() => restoreBuiltin(v)}>{t('voiceRestore')}</button>
                ) : (
                  <button className="icon-btn danger" onClick={() => hideBuiltin(v)} aria-label={t('delete')} title={t('delete')}><Icon name="trash" size={16} /></button>
                )}
              </span>
            </li>
          ))}
        </ul>
      )}
      {added.length ? (
        <ul className="user-list">
          {added.map((v) => (
            <li key={v.key}>
              <span className="avatar"><Icon name="speaker" size={16} /></span>
              <span className="user-main"><b>{v.name}</b><small>{v.lang.toUpperCase()} · {v.fish}</small></span>
              <span className="user-actions">
                <button className="icon-btn danger" onClick={() => remove(v)} aria-label={t('delete')} title={t('delete')}><Icon name="trash" size={16} /></button>
              </span>
            </li>
          ))}
        </ul>
      ) : <p className="hud-empty">{t('noAddedVoices')}</p>}
      <form className="form-grid new-user" onSubmit={add}>
        <label className="field"><span>{t('f_vname')}</span><input value={draft.name} onChange={(e) => setDraft({ ...draft, name: e.target.value })} /></label>
        <label className="field"><span>{t('f_vlang')}</span>
          <select value={draft.lang} onChange={(e) => setDraft({ ...draft, lang: e.target.value })}><option value="de">Deutsch</option><option value="en">English</option></select></label>
        <label className="field wide"><span>{t('f_vurl')}</span>
          <input value={draft.fish} placeholder="https://fish.audio/m/…" autoCapitalize="none" onChange={(e) => setDraft({ ...draft, fish: e.target.value })} /></label>
        <div className="form-actions">
          <button className="btn primary" disabled={!draft.name || draft.fish.length < 32}><Icon name="plus" size={16} /> {t('addVoice')}</button>
          {msg && <span className={msg.bad ? 'form-msg bad' : 'form-msg'}>{msg.text}</span>}
        </div>
      </form>
    </Panel>
  )
}

/* ------------------------------------------------------------------ administration (admins only) */
const SPEED_KEYS = { 0.82: 'speedCalm', 0.9: 'speedNormal', 1: 'speedBrisk' }

export function AdminPanel({ me, onBack, onSettingsChanged }) {
  const [users, setUsers] = useState([])
  const [cfg, setCfg] = useState(null)
  const [voices, setVoices] = useState(null)
  const [draft, setDraft] = useState({ display_name: '', username: '', password: '', role: 'user' })
  const [userMsg, setUserMsg] = useState(null)
  const [cfgMsg, setCfgMsg] = useState(null)

  const loadUsers = () => api('/admin/users').then(setUsers).catch(() => {})
  const loadSettings = () => api('/admin/settings').then((r) => { setCfg(r.settings); setVoices(r.voices) }).catch(() => {})
  useEffect(() => {
    loadUsers()
    loadSettings()
  }, [])

  const create = async (e) => {
    e.preventDefault()
    try {
      await api('/admin/users', { method: 'POST', body: draft })
      setDraft({ display_name: '', username: '', password: '', role: 'user' })
      setUserMsg({ text: t('userCreated') })
      loadUsers()
    } catch (x) {
      setUserMsg({ bad: true, text: x.status === 409 ? t('userTaken') : t('userRules') })
    }
  }
  const patch = async (u, body) => {
    try { await api(`/admin/users/${u.id}`, { method: 'PATCH', body }); loadUsers() } catch (x) { alert(x.status === 400 ? t('lastAdmin') : x.message) }
  }
  const resetPw = (u) => {
    const pw = prompt(t('newPwPrompt', { name: u.display_name }))
    if (pw) patch(u, { password: pw })
  }
  const remove = async (u) => {
    if (!confirm(t('delUser', { name: u.display_name }))) return
    try { await api(`/admin/users/${u.id}`, { method: 'DELETE' }); loadUsers() } catch (x) { alert(x.status === 400 ? t('lastAdmin') : x.message) }
  }
  const saveCfg = async (e) => {
    e.preventDefault()
    try {
      const r = await api('/admin/settings', { method: 'PUT', body: cfg })
      setCfg(r.settings)
      setCfgMsg({ text: t('saved') })
      onSettingsChanged?.()
    } catch (x) {
      setCfgMsg({ bad: true, text: x.message })
    }
  }
  const field = (key) => ({ value: cfg?.[key] ?? '', onChange: (e) => setCfg({ ...cfg, [key]: e.target.value }) })

  return (
    <div className="view">
      <ViewHead title={t('adminTitle')} code={t('adminCode')} onBack={onBack}>{t('adminSub')}</ViewHead>

      <Panel title={t('users')} meta={users.length}>
        <ul className="user-list">
          {users.map((u) => (
            <li key={u.id} className={u.active ? '' : 'off'}>
              <span className="avatar">{(u.display_name || u.username).slice(0, 1).toUpperCase()}</span>
              <span className="user-main">
                <b>{u.display_name}{u.id === me?.id && ` ${t('thisIsYou')}`}</b>
                <small>@{u.username} · {roleName(u.role)}{u.active ? '' : ` · ${t('disabled')}`} · {t('lastLogin')}: {u.last_login_at ? relDate(u.last_login_at) : t('never')}</small>
                <small>{plural('mem', u.memories)} · {u.conversations} {t('sessions')}</small>
              </span>
              {u.id !== me?.id && (
                <span className="user-actions">
                  <button className="btn small" onClick={() => patch(u, { role: u.role === 'admin' ? 'user' : 'admin' })}>{u.role === 'admin' ? t('makeUser') : t('makeAdmin')}</button>
                  <button className="btn small" onClick={() => resetPw(u)}>{t('resetPw')}</button>
                  <button className="btn small" onClick={() => patch(u, { active: !u.active })}>{u.active ? t('deactivate') : t('activate')}</button>
                  <button className="icon-btn danger" onClick={() => remove(u)} aria-label={t('delete')} title={t('delete')}><Icon name="trash" size={16} /></button>
                </span>
              )}
            </li>
          ))}
        </ul>
        <form className="form-grid new-user" onSubmit={create}>
          <label className="field"><span>{t('personName')}</span>
            <input value={draft.display_name} onChange={(e) => setDraft({ ...draft, display_name: e.target.value })} /></label>
          <label className="field"><span>{t('username')}</span>
            <input value={draft.username} autoCapitalize="none" onChange={(e) => setDraft({ ...draft, username: e.target.value })} /></label>
          <label className="field"><span>{t('password')}</span>
            <input type="text" value={draft.password} autoComplete="new-password" onChange={(e) => setDraft({ ...draft, password: e.target.value })} /></label>
          <label className="field"><span>{t('roleLabel')}</span>
            <select value={draft.role} onChange={(e) => setDraft({ ...draft, role: e.target.value })}>
              <option value="user">{t('role_user')}</option><option value="admin">{t('role_admin')}</option>
            </select></label>
          <div className="form-actions">
            <button className="btn primary" disabled={!draft.username || !draft.password}><Icon name="plus" size={16} /> {t('newUser')}</button>
            {userMsg && <span className={userMsg.bad ? 'form-msg bad' : 'form-msg'}>{userMsg.text}</span>}
          </div>
        </form>
      </Panel>

      {cfg && voices && (
        <Panel title={t('simonSettings')}>
          <form className="form-grid" onSubmit={saveCfg}>
            <label className="field"><span>{t('f_name')}</span><input {...field('assistant_name')} /></label>
            <label className="field"><span>{t('f_city')}</span><input {...field('city')} /></label>
            <label className="field"><span>{t('f_tz')}</span><input {...field('timezone')} placeholder="Europe/Berlin" /></label>
            <label className="field"><span>{t('f_lang')}</span>
              <select {...field('language')}><option value="de">Deutsch</option><option value="en">English</option></select></label>
            <label className="field"><span>{t('f_voice_de')}</span>
              <select {...field('voice_de')}>{voices.de.map((v) => <option key={v.key} value={v.key}>{v.name}</option>)}</select></label>
            <label className="field"><span>{t('f_voice_en')}</span>
              <select {...field('voice_en')}>{voices.en.map((v) => <option key={v.key} value={v.key}>{v.name}</option>)}</select></label>
            <label className="field"><span>{t('speedLabel')}</span>
              <select value={cfg.speed} onChange={(e) => setCfg({ ...cfg, speed: Number(e.target.value) })}>
                {voices.speeds.map((s) => <option key={s} value={s}>{t(SPEED_KEYS[s] || 'speedNormal')}</option>)}
              </select></label>
            <label className="check wide">
              <input type="checkbox" checked={!!cfg.allow_signup} onChange={(e) => setCfg({ ...cfg, allow_signup: e.target.checked })} />
              <span>{t('f_signup')}</span>
            </label>
            <label className="field wide"><span>{t('f_persona')}</span>
              <textarea rows={5} {...field('persona')} placeholder={t('personaHint')} /></label>
            <div className="form-actions">
              <button className="btn primary">{t('saveSettings')}</button>
              {cfgMsg && <span className={cfgMsg.bad ? 'form-msg bad' : 'form-msg'}>{cfgMsg.text}</span>}
            </div>
          </form>
        </Panel>
      )}

      <ModelsSection />
      <VoicesSection onChanged={() => { onSettingsChanged?.(); api('/admin/settings').then((r) => setVoices(r.voices)).catch(() => {}) }} />
    </div>
  )
}
