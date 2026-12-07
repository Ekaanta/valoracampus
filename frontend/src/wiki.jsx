// The knowledge wiki (LLM Wiki): sources -> wiki pages Simon maintains -> the schema (its rules).
import { useEffect, useRef, useState } from 'react'
import { api, uploadFile } from './api.js'
import { currentLang, t } from './i18n.js'
import Icon from './icons.jsx'
import { relDate } from './hud.jsx'
import { renderText } from './App.jsx'

const KINDS = ['topic', 'entity', 'concept', 'comparison', 'answer']
const KIND_TONE = { topic: 'blue', entity: 'purple', concept: 'green', comparison: 'orange', answer: 'green' }
const ISSUE_TONE = { broken_link: 'orange', orphan: 'blue', stale: 'purple', contradiction: 'orange', outdated: 'purple', missing_link: 'blue', thin: 'green' }
const slugify = (s) => s.toLowerCase().replace(/ß/g, 'ss').normalize('NFKD').replace(/[̀-ͯ]/g, '')
  .replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '')
const DOCS = '.pdf,.docx,.txt,.md,.csv,.json,.html,.xml,.log,text/*'

function SourceTag({ s }) {
  const icon = s.type === 'file' ? 'file' : s.type === 'chat' ? 'chat' : s.type === 'web' ? 'globe' : 'edit'
  const label = s.type === 'user' ? t('wManual') : s.name || t(`wSrc_${s.type}`)
  return <span className="src-tag" title={label}><Icon name={icon} size={14} /><span>{label}</span></span>
}

/** The three layers as in the LLM Wiki picture; each one opens its part below. */
function Layers({ stats, layer, setLayer }) {
  const L = ({ k, n, tone, title, sub, chip }) => (
    <button type="button" className={`layer tone-${tone}${layer === k ? ' on' : ''}`} onClick={() => setLayer(k)} aria-pressed={layer === k}>
      <h3><b>{n}.</b> {title}</h3>
      <p>{sub}</p>
      <span className="layer-chip">{chip}</span>
    </button>
  )
  return (
    <div className="layers">
      <L k="sources" n={1} tone="blue" title={t('wSources')} sub={t('wSourcesSub', { n: stats?.files ?? 0 })} chip={t('wSourcesChip')} />
      <div className="layer-arrow"><Icon name="arrowDown" size={18} /><span>{t('wReads')}</span></div>
      <L k="wiki" n={2} tone="green" title={t('wWiki')} sub={t('wWikiSub', { n: stats?.pages ?? 0, l: stats?.links ?? 0 })} chip={t('wWikiChip')} />
      <div className="layer-arrow"><Icon name="arrowDown" size={18} /></div>
      <L k="schema" n={3} tone="purple" title={t('wSchema')} sub={t('wSchemaSub')} chip={t('wSchemaChip')} />
    </div>
  )
}

function PageView({ id, pages, onOpen, onBack, onChanged }) {
  const [p, setP] = useState(null)
  const [edit, setEdit] = useState(null)
  const [err, setErr] = useState('')
  const box = useRef(null)
  const load = () => api(`/wiki/${id}`).then(setP).catch((x) => setErr(x.message))
  useEffect(() => { setP(null); setEdit(null); load() }, [id]) // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => { if (p?.id === id) box.current?.scrollIntoView({ block: 'start', behavior: 'smooth' }) }, [p?.id, id])
  const bySlug = Object.fromEntries(pages.map((x) => [x.slug, x]))
  const openTitle = (title) => { const hit = bySlug[slugify(title)]; if (hit) onOpen(hit.id) }

  const save = async (e) => {
    e.preventDefault()
    try {
      setP(await api(`/wiki/${id}`, { method: 'PUT', body: edit }))
      setEdit(null)
      setErr('')
      onChanged()
      load()
    } catch (x) { setErr(x.message) }
  }
  const remove = async () => {
    if (!confirm(t('wDelPage', { title: p.title }))) return
    await api(`/wiki/${id}`, { method: 'DELETE' })
    onChanged()
    onBack()
  }
  if (!p) return <div className="wiki-page"><button className="back" onClick={onBack}><Icon name="back" size={16} /> {t('wAllPages')}</button>{err && <p className="form-msg bad">{err}</p>}</div>
  if (edit) {
    return (
      <form className="wiki-page wiki-edit" onSubmit={save}>
        <label className="field"><span>{t('wTitle')}</span><input value={edit.title} maxLength={200} onChange={(e) => setEdit({ ...edit, title: e.target.value })} /></label>
        <label className="field"><span>{t('wSummary')}</span><input value={edit.summary} maxLength={400} onChange={(e) => setEdit({ ...edit, summary: e.target.value })} /></label>
        <label className="field"><span>{t('wKind')}</span>
          <select value={edit.kind} onChange={(e) => setEdit({ ...edit, kind: e.target.value })}>{KINDS.map((k) => <option key={k} value={k}>{t(`wk_${k}`)}</option>)}</select>
        </label>
        <label className="field"><span>{t('wBody')}</span><textarea rows={14} value={edit.body} onChange={(e) => setEdit({ ...edit, body: e.target.value })} /></label>
        <p className="panel-note">{t('wLinkHint')}</p>
        <div className="form-actions">
          <button className="btn primary" disabled={!edit.title.trim()}><Icon name="check" size={18} /> {t('save')}</button>
          <button type="button" className="btn ghost" onClick={() => setEdit(null)}>{t('cancel')}</button>
          {err && <span className="form-msg bad">{err}</span>}
        </div>
      </form>
    )
  }
  const linked = (p.links || []).map((s) => bySlug[s] || { slug: s, title: s.replace(/-/g, ' '), missing: true })
  return (
    <article className="wiki-page" ref={box}>
      <div className="wiki-page-top">
        <button className="back" onClick={onBack}><Icon name="back" size={16} /> {t('wAllPages')}</button>
        <span className="grow" />
        <button className="top-btn" onClick={() => setEdit({ title: p.title, summary: p.summary, kind: p.kind, body: p.body })} aria-label={t('edit')} title={t('edit')}><Icon name="edit" size={22} /></button>
        <button className="top-btn danger" onClick={remove} aria-label={t('delete')} title={t('delete')}><Icon name="trash" size={22} /></button>
      </div>
      <span className={`kind-tag tone-${KIND_TONE[p.kind] || 'blue'}`}>{t(`wk_${p.kind}`)}</span>
      <h3 className="wiki-title">{p.title}</h3>
      {p.summary && <p className="wiki-summary">{p.summary}</p>}
      <p className="wiki-meta">{t('wUpdated', { d: relDate(p.updated_at) })}</p>
      <div className="prose wiki-body">{renderText(p.body || '', openTitle)}</div>
      {linked.length > 0 && (
        <div className="wiki-rel"><h4>{t('wLinks')}</h4>
          <div className="wchips">{linked.map((x) => (
            <button key={x.slug} className={x.missing ? 'wchip missing' : 'wchip'} disabled={x.missing} onClick={() => onOpen(x.id)}
                    title={x.missing ? t('wMissing') : x.summary}>{x.title}</button>
          ))}</div>
        </div>
      )}
      {p.linked_from?.length > 0 && (
        <div className="wiki-rel"><h4>{t('wBacklinks')}</h4>
          <div className="wchips">{p.linked_from.map((x) => <button key={x.id} className="wchip" onClick={() => onOpen(x.id)}>{x.title}</button>)}</div>
        </div>
      )}
      {p.sources?.length > 0 && (
        <div className="wiki-rel"><h4>{t('wFrom')}</h4><div className="wchips">{p.sources.map((s, k) => <SourceTag key={k} s={s} />)}</div></div>
      )}
    </article>
  )
}

function NewPage({ onDone, onCancel }) {
  const [d, setD] = useState({ title: '', summary: '', kind: 'topic', body: '' })
  const [err, setErr] = useState('')
  const save = async (e) => {
    e.preventDefault()
    try { const p = await api('/wiki', { method: 'POST', body: d }); onDone(p.id) } catch (x) { setErr(x.message) }
  }
  return (
    <form className="wiki-page wiki-edit" onSubmit={save}>
      <label className="field"><span>{t('wTitle')}</span><input value={d.title} maxLength={200} autoFocus onChange={(e) => setD({ ...d, title: e.target.value })} /></label>
      <label className="field"><span>{t('wSummary')}</span><input value={d.summary} maxLength={400} onChange={(e) => setD({ ...d, summary: e.target.value })} /></label>
      <label className="field"><span>{t('wKind')}</span>
        <select value={d.kind} onChange={(e) => setD({ ...d, kind: e.target.value })}>{KINDS.map((k) => <option key={k} value={k}>{t(`wk_${k}`)}</option>)}</select>
      </label>
      <label className="field"><span>{t('wBody')}</span><textarea rows={10} value={d.body} onChange={(e) => setD({ ...d, body: e.target.value })} /></label>
      <p className="panel-note">{t('wLinkHint')}</p>
      <div className="form-actions">
        <button className="btn primary" disabled={!d.title.trim()}><Icon name="check" size={18} /> {t('save')}</button>
        <button type="button" className="btn ghost" onClick={onCancel}>{t('cancel')}</button>
        {err && <span className="form-msg bad">{err}</span>}
      </div>
    </form>
  )
}

function Sources({ stats, onChanged }) {
  const [files, setFiles] = useState(null)
  const [state, setState] = useState({}) // file id -> 'busy' | {pages} | {error}
  const input = useRef(null)
  const load = () => api('/library').then((r) => setFiles(r.files || [])).catch(() => setFiles([]))
  useEffect(() => { load() }, [])
  const done = new Set(stats?.ingested_files || [])
  const ingest = async (id) => {
    setState((s) => ({ ...s, [id]: 'busy' }))
    try {
      const r = await api('/wiki/ingest', { method: 'POST', body: { file_id: id, language: currentLang() } })
      setState((s) => ({ ...s, [id]: r }))
      onChanged()
    } catch (x) { setState((s) => ({ ...s, [id]: { error: x.message } })) }
  }
  const add = async (e) => {
    const list = [...(e.target.files || [])].slice(0, 4)
    e.target.value = ''
    for (const f of list) {
      if (f.size > 4_000_000) { alert(t('fileTooBig')); continue }
      try {
        const r = await uploadFile(f, currentLang())
        await load()
        if (r.readable) ingest(r.id)
      } catch (x) { alert(x.message) }
    }
  }
  return (
    <div className="wiki-sources">
      <div className="wiki-bar">
        <p className="panel-note grow">{t('wSourcesHint')}</p>
        <button className="btn primary" onClick={() => input.current?.click()}><Icon name="plus" size={18} /> {t('wAddSource')}</button>
        <input ref={input} type="file" multiple hidden accept={DOCS} onChange={add} />
      </div>
      <ul className="rows">
        {(files || []).map((f) => {
          const st = state[f.id]
          return (
            <li key={f.id} className="row src-row">
              <b className="tone-ic tone-blue"><Icon name={f.kind === 'image' ? 'image' : 'file'} size={20} /></b>
              <span className="row-text"><b>{f.name}</b>
                <small>{st === 'busy' ? t('wReading') : st?.error ? st.error : st?.pages ? (st.pages.length ? t('wMade', { n: st.pages.length, p: st.pages.join(', ') }) : t('wNothing')) : done.has(f.id) ? t('wInWiki') : relDate(f.created_at)}</small>
              </span>
              <button className={done.has(f.id) || st?.pages ? 'btn ghost small' : 'btn primary small'} disabled={st === 'busy'} onClick={() => ingest(f.id)}>
                {st === 'busy' ? <span className="spin" /> : <Icon name="memory" size={16} />} {done.has(f.id) || st?.pages ? t('wAgain') : t('wIngest')}
              </button>
            </li>
          )
        })}
        {files && !files.length && <li className="empty">{t('wNoFiles')}</li>}
      </ul>
      <p className="panel-note">{t('wChatsHint')}</p>
    </div>
  )
}

function Schema({ data, onSaved }) {
  const [text, setText] = useState(data.schema)
  const [msg, setMsg] = useState('')
  useEffect(() => setText(data.schema), [data.schema])
  const save = async (value) => {
    const r = await api('/wiki-schema', { method: 'PUT', body: { text: value } })
    setText(r.schema)
    setMsg(t('wSchemaSaved'))
    onSaved()
  }
  return (
    <div className="wiki-schema">
      <p className="panel-note">{t('wSchemaHint')}</p>
      <textarea rows={14} value={text} onChange={(e) => { setText(e.target.value); setMsg('') }} aria-label={t('wSchema')} />
      <div className="form-actions">
        <button className="btn primary" onClick={() => save(text)} disabled={text === data.schema}><Icon name="check" size={18} /> {t('save')}</button>
        <button className="btn ghost" onClick={() => save('')} disabled={data.schema === data.default_schema}>{t('wReset')}</button>
        {msg && <span className="form-msg">{msg}</span>}
      </div>
    </div>
  )
}

function Lint({ result, busy, onOpen, onClose }) {
  if (!result && !busy) return null
  return (
    <section className="wiki-lint" aria-live="polite">
      <div className="wiki-bar">
        <h4 className="grow">{t('wLintTitle')}</h4>
        {!busy && <button className="top-btn" onClick={onClose} aria-label={t('close')}><Icon name="x" size={22} /></button>}
      </div>
      {busy ? <p className="panel-note"><span className="spin" /> {t('wLinting')}</p>
        : !result.issues.length ? <p className="panel-note ok-note"><Icon name="check" size={18} /> {t('wLintOk', { n: result.pages })}</p>
          : (
            <ul className="rows">
              {result.issues.map((it, k) => (
                <li key={k} className="row lint-row">
                  <span className={`kind-tag tone-${ISSUE_TONE[it.type] || 'blue'}`}>{t(`wi_${it.type}`)}</span>
                  <span className="row-text">
                    {it.page_id ? <button className="link-btn" onClick={() => onOpen(it.page_id)}>{it.page}</button> : <b>{it.page}</b>}
                    {it.note && <small>{it.type === 'broken_link' ? t('wBroken', { l: it.note }) : it.note}</small>}
                  </span>
                </li>
              ))}
            </ul>
          )}
    </section>
  )
}

export function WikiSection({ onChanged }) {
  const [data, setData] = useState(null)
  const [layer, setLayer] = useState('wiki')
  const [open, setOpen] = useState(null) // page id, or 'new'
  const [q, setQ] = useState('')
  const [lint, setLint] = useState(null)
  const [linting, setLinting] = useState(false)
  const search = useRef(null)
  const load = () => api('/wiki').then(setData).catch(() => setData({ pages: [], stats: {}, schema: '', default_schema: '' }))
  useEffect(() => { load() }, [])
  const changed = () => { load(); onChanged?.() }
  const runLint = async () => {
    setLinting(true)
    setLint(null)
    try { setLint(await api('/wiki/lint', { method: 'POST', body: { language: currentLang() } })) } catch (x) { setLint({ issues: [{ type: 'thin', page: x.message }], pages: 0 }) }
    setLinting(false)
  }
  const openPage = (id) => { setLayer('wiki'); setOpen(id) }
  if (!data) return <p className="panel-note"><span className="spin" /> {t('loading')}</p>
  const words = q.trim().toLowerCase()
  const shown = data.pages.filter((p) => !words || `${p.title} ${p.summary}`.toLowerCase().includes(words))
  return (
    <div className="wiki">
      <Layers stats={data.stats} layer={layer} setLayer={(k) => { setLayer(k); setOpen(null) }} />
      <div className="wiki-ops" role="group" aria-label={t('wOps')}>
        <button className="op tone-blue" onClick={() => { setLayer('sources'); setOpen(null) }}><Icon name="plusCircle" size={20} /><span>{t('wOpIngest')}</span></button>
        <button className="op tone-green" onClick={() => { setLayer('wiki'); setOpen(null); setTimeout(() => search.current?.focus(), 50) }}><Icon name="search" size={20} /><span>{t('wOpQuery')}</span></button>
        <button className="op tone-orange" onClick={runLint} disabled={linting}><Icon name="check" size={20} /><span>{t('wOpLint')}</span></button>
      </div>
      <Lint result={lint} busy={linting} onOpen={openPage} onClose={() => setLint(null)} />

      {layer === 'sources' && <Sources stats={data.stats} onChanged={changed} />}
      {layer === 'schema' && <Schema data={data} onSaved={load} />}
      {layer === 'wiki' && (open === 'new' ? <NewPage onDone={(id) => { changed(); setOpen(id) }} onCancel={() => setOpen(null)} />
        : open ? <PageView id={open} pages={data.pages} onOpen={setOpen} onBack={() => setOpen(null)} onChanged={changed} />
          : (
            <div className="wiki-list">
              <div className="wiki-bar">
                <div className="field-search grow">
                  <Icon name="search" size={18} />
                  <input ref={search} placeholder={t('wSearch')} value={q} onChange={(e) => setQ(e.target.value)} aria-label={t('wSearch')} />
                </div>
                <button className="top-btn" onClick={() => setOpen('new')} aria-label={t('wNew')} title={t('wNew')}><Icon name="plus" size={22} /></button>
              </div>
              <ul className="rows">
                {shown.map((p) => (
                  <li key={p.id}>
                    <button className="row page-row" onClick={() => setOpen(p.id)}>
                      <b className={`tone-ic tone-${KIND_TONE[p.kind] || 'blue'}`}><Icon name="memory" size={20} /></b>
                      <span className="row-text"><b>{p.title}</b><small>{p.summary || t(`wk_${p.kind}`)}</small></span>
                      <span className="row-meta">{p.links.length ? t('wLinkCount', { n: p.links.length }) : ''}</span>
                      <Icon name="chevRight" size={20} />
                    </button>
                  </li>
                ))}
                {!shown.length && <li className="empty">{q ? t('noMatch') : t('wEmpty')}</li>}
              </ul>
            </div>
          ))}
    </div>
  )
}
