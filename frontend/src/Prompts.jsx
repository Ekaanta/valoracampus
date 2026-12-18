import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api } from './api.js'
import { t } from './i18n.js'
import Icon from './icons.jsx'

/* Simon's three prompts. Session Setup: how he works in this chat. Personality and Behavior: how he is and acts
   for this user, in every chat. The user writes them here, or simply tells Simon (he saves them himself). */
export const PROMPT_KINDS = [
  { kind: 'setup', icon: 'sliders', label: 'pSetup', hint: 'pSetupHint' },
  { kind: 'personality', icon: 'faceScan', label: 'pPersonality', hint: 'pPersonalityHint' },
  { kind: 'behavior', icon: 'bolt', label: 'pBehavior', hint: 'pBehaviorHint' },
]
export const promptLabel = (kind) => t(PROMPT_KINDS.find((p) => p.kind === kind)?.label || 'pSetup')

/** The prompts of this chat and user: { setup, personality, behavior }; reloads when the chat changes. */
export function usePrompts(convId) {
  const [prompts, setPrompts] = useState({ setup: '', personality: '', behavior: '' })
  useEffect(() => {
    let live = true
    api(`/prompts${convId ? `?conversation_id=${convId}` : ''}`).then((r) => { if (live) setPrompts(r) }).catch(() => {})
    return () => { live = false }
  }, [convId])
  return [prompts, setPrompts]
}

/** The three pills; a tap opens the prompt to read and change it. */
export function PromptPills({ prompts, onOpen }) {
  return (
    <div className="quick prompt-pills" role="group" aria-label={t('pSetup')}>
      {PROMPT_KINDS.map((p) => (
        <button key={p.kind} type="button" className={prompts[p.kind] ? 'quick-chip on' : 'quick-chip'} onClick={() => onOpen(p.kind)}
                title={t(p.hint)}>
          <Icon name={p.icon} size={15} /> <span>{t(p.label)}</span>
        </button>
      ))}
    </div>
  )
}

/** One prompt to read, write or delete. onSaved gets the server's answer (with the chat id, which is new when
    a Session Setup is written before the first question). */
export function PromptEditor({ kind, prompts, convId, onSaved, onClose }) {
  const info = PROMPT_KINDS.find((p) => p.kind === kind)
  const [text, setText] = useState(prompts[kind] || '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const box = useRef(null)
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])
  const save = async (value) => {
    setBusy(true)
    setError('')
    try {
      const r = await api('/prompts', { method: 'PUT', body: { kind, text: value, conversation_id: convId || null } })
      onSaved(r)
      onClose()
    } catch (x) { setError(x.message) } finally { setBusy(false) }
  }
  return createPortal(
    <div className="prompt-sheet-back" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <form className="prompt-sheet" role="dialog" aria-modal="true" aria-label={t(info.label)}
            onSubmit={(e) => { e.preventDefault(); save(text) }}>
        <div className="prompt-sheet-head">
          <b><Icon name={info.icon} size={18} /> {t(info.label)}</b>
          <button type="button" className="plain-x" onClick={onClose} aria-label={t('close')} title={t('close')}><Icon name="x" size={22} /></button>
        </div>
        <p className="prompt-sheet-hint">{t(info.hint)}</p>
        <textarea ref={box} value={text} onChange={(e) => setText(e.target.value)} rows={6} maxLength={4000}
                  placeholder={t('pPlaceholder')} />
        {error && <p className="form-msg bad">{error}</p>}
        <div className="prompt-sheet-actions">
          {prompts[kind] && (
            <button type="button" className="btn ghost danger" disabled={busy} onClick={() => save('')}>
              <Icon name="trash" size={16} /> {t('pClear')}
            </button>
          )}
          <span className="grow" />
          <button className="btn primary" disabled={busy || text.trim() === (prompts[kind] || '').trim()}>{t('pSave')}</button>
        </div>
      </form>
    </div>,
    document.body,
  )
}
