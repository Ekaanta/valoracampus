import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import { api, getToken, login, setupAdmin, signUp, streamChat, transcribe, uploadFile } from './api.js'
import {
  MIC, audioRunning, createSpeaker, duck, listen, micSupported, openMic, prepareFillers, realSpeech, setVoicePrefs, speak, stopSpeaking, unlockAudio,
  voicePrefs, withoutEcho, talkOverOn, echoOfAnswer, vlog, voiceDebug,
} from './voice.js'
import { AccountPanel, ActivityPanel, AdminPanel, FilesPanel, HistoryPanel, MemoryPanel, SystemsPanel, VoicePanel } from './panels.jsx'
import { Brain, Feed, Panel, ProviderList, Sessions, Telemetry } from './hud.jsx'
import { currentLang, locale, plural, speechLang, t, useLang } from './i18n.js'
import { useTheme } from './theme.js'
import Chart from './Chart.jsx'
import Sphere from './Sphere.jsx'
import Icon from './icons.jsx'
import VideoStudio from './VideoStudio.jsx'
import TalkCard from './Talk.jsx'
import Look from './Look.jsx'
import Interpreter from './Interpreter.jsx'
import { PresetsChip, PromptEditor, PromptPills, promptLabel, usePrompts } from './Prompts.jsx'
import { DownloadButton, PasswordInput, VoiceDebug, ZoomImage } from './controls.jsx'
import { VideosCard, WebCard, WebWindow, catchLinks, useWeb } from './web.jsx'

export default function App() {
  useLang() // re-render everything when the interface language changes
  const [authed, setAuthed] = useState(!!getToken())
  const [setupNeeded, setSetupNeeded] = useState(null) // true on the very first start (no account yet)
  const [allowSignup, setAllowSignup] = useState(false)
  useEffect(() => {
    fetch('/api/config').then((r) => r.json()).then((c) => {
      setSetupNeeded(!!c.setup_needed)
      setAllowSignup(!!c.allow_signup)
    }).catch(() => setSetupNeeded(false))
  }, [])
  useEffect(() => {
    const off = () => setAuthed(false)
    window.addEventListener('simon-logout', off)
    // Mobile browsers only allow audio after a user gesture: unlock on the first one.
    const unlock = () => unlockAudio()
    window.addEventListener('pointerdown', unlock, { once: true })
    window.addEventListener('keydown', unlock, { once: true })
    return () => window.removeEventListener('simon-logout', off)
  }, [])
  if (setupNeeded === null) return null
  if (setupNeeded && !authed) return <Setup onDone={() => { setSetupNeeded(false); setAuthed(true) }} />
  return authed ? <WebLinks><Shell /></WebLinks> : <Login onDone={() => setAuthed(true)} allowSignup={allowSignup} />
}

/** Every outgoing link opens in Simon's own browser window (web.jsx), which sits above everything. */
function WebLinks({ children }) {
  useEffect(() => {
    document.addEventListener('click', catchLinks)
    return () => document.removeEventListener('click', catchLinks)
  }, [])
  return <>{children}<WebWindow /></>
}

function ThemeToggle({ className = '' }) {
  const [theme, toggle] = useTheme()
  return (
    <button className={className.includes('top-btn') ? className : `icon-btn ${className}`} onClick={toggle} aria-label={theme === 'dark' ? t('toLight') : t('toDark')}
            title={theme === 'dark' ? t('lightTheme') : t('darkTheme')}>
      <Icon name={theme === 'dark' ? 'sun' : 'moon'} />
    </button>
  )
}

function LangToggle() {
  const [lang, setLang] = useLang()
  return (
    <button className="lang-btn" onClick={() => setLang(lang === 'de' ? 'en' : 'de')} aria-label={t('langSwitch')} title={t('langSwitch')}>
      <span className={lang === 'de' ? 'on' : ''}>DE</span><span className={lang === 'en' ? 'on' : ''}>EN</span>
    </button>
  )
}

/** Phones: only the current language in the top bar (tap to switch). */
function LangChip() {
  const [lang, setLang] = useLang()
  return (
    <button className="lang-chip" onClick={() => setLang(lang === 'de' ? 'en' : 'de')} aria-label={t('langSwitch')} title={t('langSwitch')}>
      {lang.toUpperCase()}
    </button>
  )
}

function Wordmark({ big = false }) {
  return <span className={big ? 'wordmark big' : 'wordmark'} aria-label="Simon">S.I.M.O.N</span>
}

/* ------------------------------------------------------------------ login and first-run setup */
function AuthFrame({ busy, title, sub, children }) {
  return (
    <div className="login">
      <div className="login-theme"><LangToggle /><ThemeToggle /></div>
      <div className="login-card">
        <div className="login-reactor"><Sphere state={busy ? 'thinking' : 'idle'} /></div>
        <Wordmark big />
        <p className="eyebrow">{title}</p>
        {sub && <p className="login-sub">{sub}</p>}
        {children}
      </div>
    </div>
  )
}

function Login({ onDone, allowSignup }) {
  const [signup, setSignup] = useState(false)
  const [form, setForm] = useState({ username: '', password: '' })
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const submit = async (e) => {
    e.preventDefault()
    setBusy(true)
    setErr('')
    try { await login(form.username, form.password); onDone() } catch (x) { setErr(x.status === 401 ? t('wrongLogin') : t('loginFailed')) }
    setBusy(false)
  }
  if (signup) return <AccountForm mode="signup" onDone={onDone} onSwitch={() => setSignup(false)} />
  return (
    <AuthFrame busy={busy} title={t('loginNeeded')}>
      <form onSubmit={submit} className="login-form stack">
        <input placeholder={t('username')} value={form.username} onChange={(e) => setForm({ ...form, username: e.target.value })}
               autoFocus autoCapitalize="none" autoComplete="username" aria-label={t('username')} />
        <PasswordInput placeholder={t('password')} value={form.password} onChange={(e) => setForm({ ...form, password: e.target.value })}
               autoComplete="current-password" aria-label={t('password')} />
        <button className="btn primary" disabled={!form.username || !form.password || busy}>{t('signIn')}</button>
      </form>
      <p className="login-err" role="alert">{err}</p>
      {allowSignup && <button className="auth-switch" onClick={() => setSignup(true)}>{t('signupLink')}</button>}
    </AuthFrame>
  )
}

const Setup = ({ onDone }) => <AccountForm mode="setup" onDone={onDone} />

/** First administrator (mode "setup") or a new user signing up on the login page (mode "signup"). */
function AccountForm({ mode, onDone, onSwitch }) {
  const [form, setForm] = useState({ display_name: '', username: '', password: '', again: '' })
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const set = (key) => (e) => setForm({ ...form, [key]: e.target.value })
  const submit = async (e) => {
    e.preventDefault()
    if (form.password !== form.again) return setErr(t('pwMismatch'))
    setBusy(true)
    setErr('')
    try {
      if (mode === 'signup') await signUp(form.username, form.password, form.display_name)
      else await setupAdmin(form.username, form.password, form.display_name)
      onDone()
    } catch (x) {
      setErr(x.status === 409 ? (mode === 'signup' ? t('userTaken') : t('alreadySetUp'))
        : x.status === 403 ? t('signupOff') : t('userRules'))
    }
    setBusy(false)
  }
  return (
    <AuthFrame busy={busy} title={mode === 'signup' ? t('signupTitle') : t('setupFirst')}
               sub={mode === 'signup' ? t('signupSub') : t('setupSub')}>
      <form onSubmit={submit} className="login-form stack">
        <input placeholder={t('displayName')} value={form.display_name} onChange={set('display_name')} autoFocus aria-label={t('displayName')} />
        <input placeholder={t('username')} value={form.username} onChange={set('username')} autoCapitalize="none" autoComplete="username" aria-label={t('username')} />
        <PasswordInput placeholder={t('password')} value={form.password} onChange={set('password')} autoComplete="new-password" aria-label={t('password')} />
        <PasswordInput placeholder={t('passwordAgain')} value={form.again} onChange={set('again')} autoComplete="new-password" aria-label={t('passwordAgain')} />
        <button className="btn primary" disabled={!form.username || !form.password || busy}>{t('createAccount')}</button>
      </form>
      <p className="login-err" role="alert">{err}</p>
      {onSwitch && <button className="auth-switch" onClick={onSwitch}>{t('haveAccount')}</button>}
    </AuthFrame>
  )
}

/* ------------------------------------------------------------------ shell */
const TABS = [
  ['core', 'tabCore', 'core'],
  ['history', 'tabSessions', 'history'],
  ['memory', 'tabMemory', 'memory'],
  ['activity', 'tabActivity', 'activity'],
  ['systems', 'tabSystems', 'cpu'],
  ['account', 'tabAccount', 'user'],
]

function Clock() {
  const [now, setNow] = useState(() => new Date())
  useEffect(() => {
    const timer = setInterval(() => setNow(new Date()), 1000)
    return () => clearInterval(timer)
  }, [])
  return (
    <span className="clock">
      <span className="clock-time">{now.toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false })}</span>
      <span className="clock-date">{now.toLocaleDateString(locale(), { weekday: 'short', day: 'numeric', month: 'short' })}</span>
    </span>
  )
}

function Shell() {
  const [view, setView] = useState('core')
  const [me, setMe] = useState(null) // the signed-in user
  const [, setLang] = useLang()
  const [convs, setConvs] = useState([])
  const [convId, setConvId] = useState(null)
  const [alerts, setAlerts] = useState([])
  const [task, setTask] = useState(null) // a routine's task for Simon to carry out: { text, at }
  const [setup, setSetup] = useState([]) // server setup problems (missing database / AI key)
  const [stats, setStats] = useState(null)
  const [providers, setProviders] = useState([])
  const [memories, setMemories] = useState([])
  const [activity, setActivity] = useState([])
  const [voices, setVoices] = useState(null) // voice picker choices from the server
  const [orb, setOrb] = useState('idle') // shared with the telemetry panel
  // phones and tablets: the bottom menu starts folded away every time Simon opens; the ^ arrow unfolds it
  const [menuOpen, setMenuOpen] = useState(false)
  const toggleMenu = () => setMenuOpen(!menuOpen)
  const [drawer, setDrawer] = useState(false) // the ≡ menu (phones)
  useEffect(() => {
    if (!drawer) return undefined
    const esc = (e) => { if (e.key === 'Escape') setDrawer(false) }
    document.addEventListener('keydown', esc)
    return () => document.removeEventListener('keydown', esc)
  }, [drawer])
  const seen = useRef(new Set())

  const refreshConvs = useCallback(() => api('/conversations').then(setConvs).catch(() => {}), [])
  const refreshDeck = useCallback(() => {
    api('/stats').then(setStats).catch(() => {})
    api('/providers').then(setProviders).catch(() => {})
    api('/memories').then(setMemories).catch(() => {})
    api('/activity?limit=40').then(setActivity).catch(() => {})
  }, [])
  const refreshAll = useCallback(() => { refreshConvs(); refreshDeck() }, [refreshConvs, refreshDeck])

  useEffect(() => {
    refreshAll()
    api('/voices').then(setVoices).catch(() => {})
    api('/me').then((m) => {
      setMe(m)
      // a new device starts in the language the administrator chose
      try { if (!localStorage.getItem('simon_lang') && m.language) setLang(m.language) } catch { /* private mode */ }
    }).catch(() => {})
    fetch('/api/health').then((r) => r.json()).then((h) => setSetup(h.problems || [])).catch(() => {})
    const timer = setInterval(() => { if (!document.hidden) refreshDeck() }, 15000)
    return () => clearInterval(timer)
  }, [refreshAll, refreshDeck])

  // Reminders: every open device polls; due reminders pop up and are spoken.
  useEffect(() => {
    const poll = async () => {
      try {
        const due = await api('/notifications')
        const key = (r) => `${r.id}@${r.due_at}` // a routine comes again with the same id at its next time
        const fresh = due.filter((r) => !seen.current.has(key(r)))
        fresh.forEach((r) => seen.current.add(key(r)))
        if (!fresh.length) return
        setAlerts((a) => [...a.filter((x) => !fresh.some((r) => r.id === x.id)), ...fresh])
        const tasks = fresh.filter((r) => r.task)
        if (tasks.length) { // a routine with a task: Simon carries it out (spoken) in the chat
          setView('core')
          setTask({ text: tasks.map((r) => r.task).join('\n'), at: Date.now() })
          if (tasks.length === fresh.length) return // Simon answers it aloud; no extra reminder sentence
        }
        fresh.forEach((r) => {
          if ('Notification' in window && Notification.permission === 'granted') new Notification('Simon', { body: r.text })
        })
        speak(t('reminder', { text: fresh.filter((r) => !r.task).map((r) => r.text).join('. ') }), speechLang())
      } catch { /* offline */ }
    }
    poll()
    const timer = setInterval(poll, 20000)
    return () => clearInterval(timer)
  }, [])

  const dismiss = (id) => {
    setAlerts((a) => a.filter((r) => r.id !== id))
    api(`/reminders/${id}/done`, { method: 'POST' }).catch(() => {})
  }

  const open = (id) => { setConvId(id); setView('core') }
  const back = () => setView('core')
  const free = !stats?.paid_answers

  return (
    <div className={`os view-${view}${menuOpen ? '' : ' menu-folded'}`}>
      <header className="topbar hud">
        <LangChip />
        <Wordmark />
        <div id="topbar-slot" className="topbar-slot" />
        <span className="edition">{t('edition')}</span>
        <span className="grow" />
        <div className="pills" aria-label="Status">
          <span className={`pill ${free ? 'ok' : 'amber'}`}><i />{free ? t('freeMode') : t('paidCalls', { n: stats.paid_answers })}</span>
          <span className="pill">{t('brain')} · {stats?.last_provider || providers[0]?.name || '—'}</span>
          <span className="pill wide-only">{t('answersPill', { n: stats?.answers ?? '—' })}</span>
          <span className="pill wide-only">{t('memoriesPill', { n: stats?.memories ?? '—' })}</span>
          <span className="pill wide-only">{t('toolsPill', { n: stats?.tools_run ?? '—' })}</span>
        </div>
        <Clock />
        <LangToggle />
        <ThemeToggle className="theme-btn" />
        {me?.role === 'admin' && (
          <button className="icon-btn admin-btn" onClick={() => setView('admin')} aria-label={t('adminTitle')} title={t('adminTitle')}><Icon name="gear" /></button>
        )}
        {me && (
          <button className="user-btn" onClick={() => setView('account')} aria-label={t('accTitle')} title={t('accTitle')}>
            <span className="avatar">{(me.display_name || me.username).slice(0, 1).toUpperCase()}</span>
            <span className="user-name">{me.display_name}</span>
          </button>
        )}
        <button className="icon-btn newchat-btn" onClick={() => open(null)} aria-label={t('startNew')} title={t('startNew')}>
          <Icon name="chatPlus" size={20} />
        </button>
        <button className="icon-btn menu-btn" onClick={() => setDrawer(true)} aria-label={t('menu')} title={t('menu')} aria-expanded={drawer}>
          <Icon name="menu" size={20} />
        </button>
      </header>

      {drawer && ( /* phones: everything in one place - new chat, recent conversations, pages, theme, language */
        <div className="drawer-wrap" onClick={() => setDrawer(false)}>
          <nav className="drawer" aria-label={t('menu')} onClick={(e) => e.stopPropagation()}>
            <div className="drawer-head">
              <Wordmark />
              <button className="icon-btn" onClick={() => setDrawer(false)} aria-label={t('close')} title={t('close')}><Icon name="x" size={20} /></button>
            </div>
            <button className="drawer-item strong" onClick={() => { open(null); setDrawer(false) }}>
              <Icon name="chatPlus" size={20} /><span>{t('newSession')}</span>
            </button>
            {convs.length > 0 && <p className="drawer-title">{t('recent')}</p>}
            {convs.slice(0, 5).map((c) => (
              <button key={c.id} className={view === 'core' && c.id === convId ? 'drawer-item small on' : 'drawer-item small'}
                      onClick={() => { open(c.id); setDrawer(false) }}>
                <span>{c.title}</span>
              </button>
            ))}
            <p className="drawer-title">{t('menu')}</p>
            {[...TABS, ['files', 'filesTitle', 'file'], ['voice', 'voiceLabel', 'speaker'], ...(me?.role === 'admin' ? [['admin', 'adminTitle', 'gear']] : [])].map(([k, label, icon]) => (
              <button key={k} className={view === k ? 'drawer-item on' : 'drawer-item'} onClick={() => { setView(k); setDrawer(false) }}>
                <Icon name={icon} size={20} /><span>{t(label)}</span>
              </button>
            ))}
            <div className="drawer-foot"><LangToggle /><ThemeToggle /></div>
          </nav>
        </div>
      )}

      <div className="deck">
        <aside className="wing wing-left" aria-label={t('neuralCore')}>
          <Panel title={t('neuralCore')} meta={plural('model', providers.length)} onOpen={() => setView('systems')} className="grow-panel">
            <div className="hud-scroll"><ProviderList providers={providers} stats={stats} /></div>
          </Panel>
          <Panel title={t('telemetry')} meta={t(`s_${orb}`)}>
            <Telemetry stats={stats} />
          </Panel>
        </aside>

        <main className="stage hud">
          <div className="alerts" aria-live="polite">
            {setup.length > 0 && (
              <div className="alert setup" role="alert">
                <Icon name="warn" size={18} />
                <span className="grow">
                  <b>{t('setupTitle')}</b>
                  {setup.map((p) => <span key={p} className="setup-line">{p}</span>)}
                </span>
              </div>
            )}
            {alerts.map((r) => (
              <div key={r.id} className="alert">
                <Icon name="bell" size={18} />
                <span className="grow">{r.text}</span>
                <button className="btn small" onClick={() => dismiss(r.id)}>{t('done')}</button>
              </div>
            ))}
          </div>
          {view === 'core' && (
            <ChatView convId={convId} setConvId={setConvId} onChanged={refreshAll} orb={orb} setOrb={setOrb} onNew={() => open(null)}
                      task={task} onTaskTaken={() => setTask(null)}
                      voices={voices} me={me} menuFolded={!menuOpen} />
          )}
          {view === 'memory' && <MemoryPanel onBack={back} onChanged={refreshDeck} />}
          {view === 'activity' && <ActivityPanel onBack={back} />}
          {view === 'systems' && <SystemsPanel onBack={back} providers={providers} stats={stats} />}
          {view === 'account' && <AccountPanel me={me} onMe={setMe} onBack={back} onAdmin={() => setView('admin')} onFiles={() => setView('files')} />}
          {view === 'files' && <FilesPanel onBack={back} />}
          {view === 'voice' && <VoicePanel voices={voices} onBack={back} />}
          {view === 'admin' && me?.role === 'admin' && (
            <AdminPanel me={me} onBack={back} onSettingsChanged={() => api('/voices').then(setVoices).catch(() => {})} />
          )}
          {view === 'history' && (
            <HistoryPanel onBack={back} convs={convs} convId={convId} onOpen={open} onNew={() => open(null)}
                          onChanged={(id) => { if (id === convId) setConvId(null); refreshAll() }} />
          )}
        </main>

        <aside className="wing wing-right" aria-label={t('secondBrain')}>
          <Panel title={t('secondBrain')} meta={plural('note', memories.length)} onOpen={() => setView('memory')}>
            <Brain memories={memories} onPick={() => setView('memory')} />
          </Panel>
          <Panel title={t('sessions')} meta={convs.length} onOpen={() => setView('history')} className="grow-panel">
            <button className="btn-new" onClick={() => open(null)}><Icon name="chatPlus" size={16} /> {t('newSession')}</button>
            <div className="hud-scroll"><Sessions convs={convs} convId={view === 'core' ? convId : null} onOpen={open} /></div>
          </Panel>
          <Panel title={t('liveFeed')} onOpen={() => setView('activity')} className="grow-panel">
            <div className="hud-scroll"><Feed items={activity} /></div>
          </Panel>
        </aside>
      </div>

      <VoiceDebug />
      <div className="menu-dock">
        {menuOpen && ( /* page icons only, no words */
          <nav className="tabbar" aria-label="Navigation">
            {TABS.map(([k, label, icon]) => (
              <button key={k} className={view === k ? 'active' : ''} onClick={() => setView(k)} aria-current={view === k ? 'page' : undefined}
                      aria-label={t(label)} title={t(label)}>
                <Icon name={icon} size={20} />
              </button>
            ))}
          </nav>
        )}
        <button className="menu-fold" onClick={toggleMenu} aria-expanded={menuOpen} aria-label={menuOpen ? t('menuHide') : t('menuShow')}
                title={menuOpen ? t('menuHide') : t('menuShow')}>
          <Icon name={menuOpen ? 'chevDown' : 'chevUp'} size={16} />
        </button>
      </div>
    </div>
  )
}

/* ------------------------------------------------------------------ chat */
const SUGGESTIONS = [['sWeather', 'qWeather'], ['sMarkets', 'qMarkets'], ['sReminder', 'qReminder'], ['sMemory', 'qMemory']]
const STATES = ['idle', 'listening', 'thinking', 'speaking']

/** True while the media query matches (e.g. the phone layout). */
function useMedia(query) {
  const [on, setOn] = useState(() => (typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(query).matches : false))
  useEffect(() => {
    const mq = window.matchMedia(query)
    const change = () => setOn(mq.matches)
    mq.addEventListener('change', change)
    return () => mq.removeEventListener('change', change)
  }, [query])
  return on
}

function greeting() {
  const h = new Date().getHours()
  return h >= 5 && h < 12 ? t('morning') : h >= 12 && h < 18 ? t('day') : t('evening')
}

const timeOf = (m) => new Date(m.created_at || m.at || Date.now()).toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit' })
const toolLabel = (name) => (t(`t_${name}`) === `t_${name}` ? name : t(`t_${name}`))

function ChatView({ convId, setConvId, onChanged, orb, setOrb, onNew, voices, me, menuFolded, task, onTaskTaken }) {
  const [messages, setMessages] = useState([])
  const [input, setInput] = useState('')
  const [busy, setBusy] = useState(false)
  const [interim, setInterim] = useState('')
  // A conversation (one tap on the sphere): the microphone stays open, like a phone call, until the next tap
  const [talk, setTalk] = useState(false)
  const talkRef = useRef(false)
  // the mic in the composer: speech to text into the message box (nothing is sent by itself)
  const [dictating, setDictating] = useState(false)
  const dictation = useRef(null)
  // files attached to the next message: { key, id, name, kind, state: 'up' | 'ok' | 'bad', note }
  const [attached, setAttached] = useState([])
  const fileInput = useRef(null)
  // Simon looks (camera or screen): while open, every question carries the current picture (Look.jsx)
  const [looking, setLooking] = useState(false)
  const lookingRef = useRef(false)
  lookingRef.current = looking
  const lookRef = useRef(null)
  const [interp, setInterp] = useState(null) // the live interpreter: { source, target } (Interpreter.jsx)
  // the microphone of a running conversation can be muted (Simon still answers what you type)
  const [muted, setMutedState] = useState(false)
  const mutedRef = useRef(false)
  const restState = () => (talkRef.current && !mutedRef.current ? 'listening' : 'idle')
  // while Simon's browser window is open or a video plays, he does not listen (the video's sound is not the user)
  const web = useWeb()
  const webBusyRef = useRef(false)
  useEffect(() => {
    webBusyRef.current = web.busy
    if (web.busy) { stopSpeaking(); duck(false); talkState.current.barge = null }
    mic.current?.setMuted(web.busy || mutedRef.current)
  }, [web.busy])
  const [hiddenPic, setHiddenPic] = useState(null) // a picture the user closed (the sphere shows again)
  const [prompts, setPrompts] = usePrompts(convId) // Session Setup (this chat), Personality, Behavior
  const [editing, setEditing] = useState(null) // the prompt open in the editor
  const narrow = useMedia('(max-width: 1199px)') // phones and tablets: the bottom menu can be folded
  const sideways = useMedia('(orientation: landscape) and (max-height: 500px)') // a phone turned sideways: 2 lines fit
  // Tall screens have room for the 3-line text box under the full-size sphere with the menu open; on short ones
  // (a phone browser with its address bar) the text stays one line each, so nothing has to scroll or overlap.
  const [roomy] = useState(() => {
    const probe = document.createElement('div')
    probe.style.cssText = 'position:fixed;visibility:hidden;padding-top:env(safe-area-inset-top);padding-bottom:env(safe-area-inset-bottom)'
    document.body.appendChild(probe)
    const cs = getComputedStyle(probe)
    const safe = (parseFloat(cs.paddingTop) || 0) + (parseFloat(cs.paddingBottom) || 0)
    probe.remove()
    return window.innerHeight - safe >= 480 + 0.58 * Math.min(window.innerWidth, 480) + 40
  })
  const phone = useMedia('(max-width: 899px)') // text mode on phones: the small sphere sits in the top bar
  const [slot, setSlot] = useState(null)
  useEffect(() => { setSlot(document.getElementById('topbar-slot')) }, [])
  // voice: the sphere stays large and only the current words show below it; text: the full chat
  const [mode, setModeState] = useState(() => { try { return localStorage.getItem('simon_mode') || 'voice' } catch { return 'voice' } })
  const setMode = (m) => { setModeState(m); try { localStorage.setItem('simon_mode', m) } catch { /* private mode */ } }
  const [spoken, setSpoken] = useState(null) // { all, from, at }: what Simon has said so far; this piece starts at `from`
  const turnRef = useRef(0) // the latest send/replay; older ones must not reset the state
  const skipLoad = useRef(false)
  const listener = useRef(null) // one-time listening (browsers without the conversation microphone)
  const bottom = useRef(null)
  const textarea = useRef(null)
  const convRef = useRef(convId) // callbacks from older renders call send()
  convRef.current = convId
  const busyRef = useRef(false) // callbacks from older renders must see the current value
  const markBusy = (on) => { busyRef.current = on; setBusy(on) }
  const abortRef = useRef(null) // stops the answer while it is still being written
  const heardRef = useRef('') // what Simon has already said aloud of the current answer
  const answerRef = useRef('') // the whole text of the answer Simon is giving (or replaying) right now
  const mic = useRef(null) // the open conversation microphone
  // the user's turn in a conversation: the pieces said so far and how they relate to Simon's last answer
  const talkState = useRef({
    parts: [], replaceLast: false, interrupted: null, lastQuestion: '', lastInterrupted: null,
    speakingSince: 0, replay: false, chain: Promise.resolve(), idle: null, barge: null,
    quietSince: 0, // when Simon last stopped speaking (the echo of his last words may still arrive)
    ignoredOver: false, // (diagnostics) sound over Simon was already reported for this answer
  })

  useEffect(() => {
    if (skipLoad.current) { skipLoad.current = false; return }
    if (!convId) { setMessages([]); return }
    api(`/conversations/${convId}`).then((rows) => setMessages(rows.map((m) => ({ ...m, tools: [] })))).catch(() => {})
  }, [convId])

  // The text window follows the conversation: it opens at the latest message and stays there while answers
  // come in. Scrolling up to read stops the following; the arrow button (or a new question) brings it back.
  const scroller = useRef(null)
  const stick = useRef(true)
  const [away, setAway] = useState(false)
  const toLatest = useCallback((smooth = false) => {
    const el = scroller.current
    if (!el) return
    stick.current = true
    setAway(false)
    el.scrollTo({ top: el.scrollHeight, behavior: smooth ? 'smooth' : 'auto' })
  }, [])
  const onThreadScroll = () => {
    const el = scroller.current
    if (!el) return
    const gap = el.scrollHeight - el.scrollTop - el.clientHeight
    stick.current = gap < 80
    setAway(gap > 240)
  }
  const shownCount = useRef(0)
  useLayoutEffect(() => {
    const last = messages[messages.length - 1]
    if (messages.length > shownCount.current && last?.role === 'user') stick.current = true // the user just asked
    shownCount.current = messages.length
    if (stick.current) toLatest()
  }, [messages, interim, toLatest])
  const threadShown = mode !== 'voice' && messages.length > 0
  useLayoutEffect(() => { if (threadShown) toLatest() }, [threadShown, convId, toLatest]) // opening text mode or a chat
  useEffect(() => { // pictures, charts and code that finish loading later make the thread taller
    const el = scroller.current
    if (!threadShown || !el || !window.ResizeObserver) return undefined
    const keep = new ResizeObserver(() => { if (stick.current) el.scrollTop = el.scrollHeight })
    for (const child of el.children) keep.observe(child)
    keep.observe(el)
    return () => keep.disconnect()
  }, [threadShown, convId])

  useEffect(() => { // auto-grow the composer
    const el = textarea.current
    if (!el) return
    el.style.height = 'auto'
    el.style.height = `${Math.min(el.scrollHeight, 150)}px`
  }, [input])

  useEffect(() => () => {
    listener.current?.stop()
    mic.current?.close()
    clearTimeout(talkState.current.idle)
    abortRef.current?.abort()
    stopSpeaking()
    setOrb('idle')
  }, [setOrb])

  const patchLast = (fn) => setMessages((ms) => {
    const copy = [...ms]
    copy[copy.length - 1] = fn({ ...copy[copy.length - 1] })
    return copy
  })

  // spoken: the answer is read aloud (the question came by voice, or a conversation is open)
  // interrupted: the part of Simon's previous answer the user heard before talking over him
  // replaceLast: the user had only paused; this question completes the previous one and replaces it
  const send = async (text, { allowPaid = false, spoken = false, interrupted = null, replaceLast = false, files = [] } = {}) => {
    if (busyRef.current) return
    unlockAudio()
    markBusy(true)
    setOrb('thinking')
    stopSpeaking()
    const turn = ++turnRef.current
    const ts = talkState.current
    heardRef.current = ''
    answerRef.current = ''
    ts.speakingSince = 0
    ts.replay = false
    ts.barge = null
    if (text) ts.lastQuestion = text
    // Voice answers start with the first finished sentence, while the rest is still being written.
    const speaker = spoken || talkRef.current
      ? createSpeaker(speechLang(), {
        filler: spoken && talkOverOn(), // "Moment." while the answer is worked out (not when taking turns: he would not hear the user)
        onStart: () => { ts.speakingSince = performance.now(); ts.ignoredOver = false; setOrb('speaking'); vlog('Simon speaks') },
        onSentence: (s) => {
          const before = heardRef.current
          heardRef.current = before ? `${before} ${s}` : s
          setSpoken({ all: heardRef.current, from: before ? before.length + 1 : 0, at: performance.now() })
        },
      })
      : null
    const ctl = new AbortController()
    abortRef.current = ctl
    const now = new Date().toISOString()
    setMessages((ms) => [...ms, ...(text ? [{ role: 'user', content: text, created_at: now, files }] : []),
      { role: 'assistant', content: '', cards: [], tools: [], created_at: now }])
    if (text && lookingRef.current) { // Simon looks: the current camera or screen picture goes with the question
      patchLast((m) => ({ ...m, status: t('lookReading') }))
      const seen = await lookPicture()
      if (seen) {
        files = [...files, seen]
        setMessages((ms) => ms.map((m, i) => (i === ms.length - 2 && m.role === 'user' ? { ...m, files: [...(m.files || []), seen] } : m)))
      }
      if (ctl.signal.aborted) return // the user cut in meanwhile
    }
    let finished = false
    const finish = async () => {
      if (finished) return
      finished = true
      if (abortRef.current === ctl) abortRef.current = null // after "done" the server still learns memories
      if (turnRef.current === turn) markBusy(false) // (when the user cut in, that already happened)
      onChanged()
      if (speaker) {
        speaker.end()
        await speaker.done
        if (turnRef.current === turn) setSpoken(null)
      }
      if (turnRef.current !== turn) return // a newer question, or the user cutting in, took over
      if (ts.speakingSince) { ts.quietSince = performance.now(); vlog('Simon finished, listening') }
      ts.speakingSince = 0
      setOrb(restState()) // in a conversation Simon simply listens again
      armClose()
    }
    // When no AI provider answers (free limits), Simon tries again by himself twice before he gives up,
    // so a conversation does not stop at the first busy moment. The question is already saved on the
    // server, so a new attempt only asks for the answer to it again.
    for (let attempt = 0; ; attempt++) {
    let failure = null
    const body = attempt === 0 ? {
      message: text, conversation_id: convRef.current, allow_paid: allowPaid, language: currentLang(),
      spoken: !!speaker, ...(interrupted !== null ? { interrupted } : {}), ...(replaceLast ? { replace_last: true } : {}),
      ...(files.length ? { files: files.map((f) => f.id) } : {}),
    } : { message: null, conversation_id: convRef.current, allow_paid: allowPaid, language: currentLang(), spoken: !!speaker }
    try {
      await streamChat(body, (ev) => {
        if (ev.type === 'conversation' && ev.id !== convRef.current) {
          skipLoad.current = true
          convRef.current = ev.id
          setConvId(ev.id)
        } else if (ev.type === 'status') patchLast((m) => ({ ...m, status: ev.text }))
        else if (ev.type === 'provider') patchLast((m) => ({ ...m, provider: ev.name, model: ev.model }))
        else if (ev.type === 'token') {
          answerRef.current += ev.text
          speaker?.push(ev.text)
          patchLast((m) => ({ ...m, status: null, content: m.content + ev.text }))
        }
        else if (ev.type === 'route') speaker?.route(ev.route, ev.kind) // the quick check: small talk gets no phrase
        else if (ev.type === 'tool') {
          if (ev.status === 'running') speaker?.task(ev.kind)
          patchLast((m) => ({ ...m, tools: [...m.tools.filter((x) => x.name !== ev.name), ev] }))
        }
        else if (ev.type === 'look') setLooking(true) // "Simon, look at this": the camera opens
        else if (ev.type === 'interpreter') openInterpreter(ev.source, ev.target)
        else if (ev.type === 'prompt') { // Simon saved an instruction into one of his prompts
          setPrompts((p) => ({ ...p, [ev.kind]: ev.text }))
          patchLast((m) => ({ ...m, cards: [...(m.cards || []), ev] }))
        }
        else if (['chart', 'link', 'links', 'gallery', 'videos', 'web', 'weather', 'talk', 'image', 'video', 'approval', 'email', 'event', 'wiki', 'file'].includes(ev.type)) { // a new video starts producing at once
          patchLast((m) => ({ ...m, cards: [...(m.cards || []), ev.type === 'video' ? { ...ev, fresh: true } : ev] }))
        }
        else if (ev.type === 'paid_required') patchLast((m) => ({ ...m, paid: ev }))
        else if (ev.type === 'error' && ev.retryable && attempt < 2 && !answerRef.current && convRef.current) failure = ev
        else if (ev.type === 'error') patchLast((m) => ({ ...m, error: ev.message, retryable: !!ev.retryable, retryAfter: ev.retry_after || 0 }))
        else if (ev.type === 'done') { // the server keeps learning memories after this
          if (ev.message_id) patchLast((m) => ({ ...m, id: ev.message_id }))
          finish()
        }
      }, ctl.signal)
    } catch (x) {
      if (ctl.signal.aborted) break
      if (attempt < 2 && !answerRef.current && convRef.current && x.status !== 401) failure = { retry_after: 0 }
      else patchLast((m) => ({ ...m, error: x.message, retryable: true, retryAfter: 0 }))
    }
    if (!failure || ctl.signal.aborted || turnRef.current !== turn) break
    patchLast((m) => ({ ...m, status: t('retrying'), tools: [] }))
    await new Promise((r) => setTimeout(r, Math.min(20, Math.max(3, failure.retry_after || 0)) * 1000))
    if (ctl.signal.aborted || turnRef.current !== turn) break
    }
    finish()
  }

  /* A real conversation: after one tap the microphone stays open. Whenever the user talks, Simon notices
     it at once. While he is silent, he listens. While he is still thinking, or has only just begun to
     answer, the user had not finished (they only paused): he stops, and what they say now is joined to
     the question before. In the middle of an answer he stops and answers what was said, knowing how much
     of his answer they heard. */
  const armClose = () => { // the conversation ends by itself after a long time without anybody talking
    const ts = talkState.current
    clearTimeout(ts.idle)
    if (!talkRef.current) return
    ts.idle = setTimeout(() => {
      if (!talkRef.current) return
      if (busyRef.current || ts.speakingSince || mic.current?.talking || ts.parts.length) { armClose(); return }
      endTalk()
    }, MIC.closeAfterMs)
  }

  // Back from the background (or the phone took the microphone away): the audio is resumed and, in a
  // conversation, a fresh microphone is opened, so Simon can be talked to at once again. A check every two
  // seconds catches a microphone that went silent anyway; a tap anywhere wakes the audio when the phone keeps it
  // stopped (iPhones only allow that after a tap).
  const reopening = useRef(false)
  const reopenMic = async (why) => {
    if (!talkRef.current || reopening.current) return
    reopening.current = true
    try {
      unlockAudio()
      for (let attempt = 0; attempt < 3 && talkRef.current; attempt++) {
        if (attempt) await new Promise((r) => setTimeout(r, 700))
        if (!audioRunning()) unlockAudio()
        const old = mic.current
        mic.current = null
        old?.close()
        vlog(`${why}: the microphone is opened again`)
        const m = await openMic({ onSpeech: userStarts, onUtterance: userSaid })
        if (!talkRef.current) { m?.close(); return }
        if (!m) continue
        mic.current = m
        if (mutedRef.current || webBusyRef.current) m.setMuted(true)
        if (!busyRef.current && !talkState.current.speakingSince) setOrb(mutedRef.current ? 'idle' : 'listening')
        setInterim(audioRunning() ? '' : t('tapToListen'))
        armClose()
        return
      }
      if (talkRef.current && !mic.current) setInterim(t('tapToListen'))
    } finally { reopening.current = false }
  }
  const reopenRef = useRef(reopenMic)
  reopenRef.current = reopenMic
  useEffect(() => {
    const back = () => {
      if (document.visibilityState !== 'visible') return
      unlockAudio()
      // an answer may have been finished on the server while the app was closed: show the chat as it is now
      setTimeout(() => {
        const id = convRef.current
        if (!id || busyRef.current) return
        api(`/conversations/${id}`).then((rows) => {
          if (convRef.current !== id || busyRef.current) return
          setMessages((ms) => {
            const last = rows[rows.length - 1]
            const mine = ms[ms.length - 1]
            const newer = rows.length > ms.length || (last && mine && last.role === 'assistant'
              && (last.content || '').length > (mine.content || '').length)
            return newer ? rows.map((m) => ({ ...m, tools: [] })) : ms
          })
        }).catch(() => {})
      }, 600)
      if (talkRef.current) setTimeout(() => reopenRef.current('back in the app'), 350) // let the page settle first
    }
    const tap = () => {
      if (!talkRef.current) return
      if (!audioRunning() || !mic.current) { unlockAudio(); reopenRef.current('tap') }
    }
    const watch = setInterval(() => {
      const ts = talkState.current
      if (talkRef.current && document.visibilityState === 'visible' && audioRunning() && !reopening.current
          && !busyRef.current && !ts.speakingSince && !ts.replay // never while he speaks or thinks
          && (!mic.current || mic.current.lost?.())) { // (stopped audio waits for a tap: see above)
        reopenRef.current('the microphone went silent')
      }
    }, 2000)
    document.addEventListener('visibilitychange', back)
    window.addEventListener('pageshow', back)
    document.addEventListener('pointerdown', tap, true)
    return () => {
      clearInterval(watch)
      document.removeEventListener('visibilitychange', back)
      window.removeEventListener('pageshow', back)
      document.removeEventListener('pointerdown', tap, true)
    }
  }, [])

  const startTalk = async () => {
    if (talkRef.current) {
      if (!mic.current?.lost?.()) return
      endTalk() // the old microphone is gone: start again with a new one
    }
    unlockAudio()
    prepareFillers(speechLang()) // the short "Moment." phrases for this voice, ready before the first answer
    setMode('voice')
    if (dictation.current) stopDictation()
    if (!micSupported()) return startListening()
    talkRef.current = true
    setTalk(true)
    setInterim('')
    if (!busyRef.current && !talkState.current.speakingSince) setOrb(mutedRef.current ? 'idle' : 'listening')
    const m = await openMic({ onSpeech: userStarts, onUtterance: userSaid })
    if (!talkRef.current) { m?.close(); return } // ended meanwhile
    if (!m) { // no microphone access: listen once the browser's way (it shows why)
      talkRef.current = false
      setTalk(false)
      return startListening()
    }
    mic.current = m
    if (mutedRef.current) { m.setMuted(true); setInterim(t('mutedNote')) } // started while muted
    else if (webBusyRef.current) m.setMuted(true) // a video is playing
    armClose()
  }

  const endTalk = () => {
    const ts = talkState.current
    talkRef.current = false
    setTalk(false)
    mic.current?.close()
    mic.current = null
    clearTimeout(ts.idle)
    ts.parts = []
    ts.interrupted = null
    ts.replaceLast = false
    ts.barge = null
    duck(false)
    setInterim('')
    if (!busyRef.current && !ts.speakingSince) setOrb('idle')
  }

  // Mute: Simon does not listen until unmuted (also when a conversation is started while muted).
  const toggleMute = () => {
    const on = !mutedRef.current
    mutedRef.current = on
    setMutedState(on)
    mic.current?.setMuted(on || webBusyRef.current)
    if (on) { talkState.current.barge = null; duck(false) } // what was being heard is dropped
    if (!talkRef.current) return
    setInterim(on ? t('mutedNote') : '')
    if (!busyRef.current && !talkState.current.speakingSince) setOrb(on ? 'idle' : 'listening')
  }

  // the + in the input box: attach files (their text goes to Simon with the next message; pictures are
  // described by a vision model when they arrive)
  const onFiles = async (e) => {
    const list = [...(e.target.files || [])].slice(0, 6)
    e.target.value = ''
    for (const f of list) {
      const key = `${Date.now()}-${Math.random()}`
      const set = (patch) => setAttached((a) => a.map((x) => (x.key === key ? { ...x, ...patch } : x)))
      const image = f.type.startsWith('image/')
      setAttached((a) => [...a, { key, name: f.name, state: 'up', kind: image ? 'image' : 'file', preview: image ? URL.createObjectURL(f) : null }])
      const file = image ? await shrinkImage(f) : f
      if (file.size > 4_000_000) { set({ state: 'bad', note: t('fileTooBig') }); continue }
      try {
        const r = await uploadFile(file, currentLang())
        set({ state: r.readable ? 'ok' : 'bad', id: r.id, kind: r.kind, note: r.readable ? '' : t('fileUnreadable') })
      } catch (x) { set({ state: 'bad', note: x.message }) }
    }
  }

  // The picture Simon is looking at right now, uploaded and read by a vision model; null without one.
  const lookPicture = async () => {
    const file = await lookRef.current?.capture()
    if (!file) return null
    try {
      const r = await uploadFile(file, currentLang())
      return r.readable ? { id: r.id, name: file.name, kind: 'image', preview: URL.createObjectURL(file) } : null
    } catch { return null }
  }

  // "Ask Simon" in the camera window: the question typed in the box, or "What do you see?"
  const lookAsk = () => {
    if (busyRef.current || attached.some((a) => a.state === 'up')) return
    const ready = attached.filter((a) => a.state === 'ok')
    const text = input.trim() || t('lookQuestion')
    if (dictation.current) stopDictation()
    setInput('')
    setAttached([])
    send(text, { spoken: mode === 'voice' || talkRef.current, files: ready.map((a) => ({ id: a.id, name: a.name, kind: a.kind, preview: a.preview })) })
  }

  const openInterpreter = (source, target) => {
    if (talkRef.current) endTalk() // the interpreter has its own microphones
    if (dictation.current) stopDictation()
    stopSpeaking()
    setInterp({ source, target })
  }

  // A routine is due (e.g. the morning briefing at 7:30): Simon carries out its task, spoken, once he is free.
  useEffect(() => {
    if (!task) return undefined
    const run = () => {
      if (busyRef.current || talkState.current.speakingSince) return false
      onTaskTaken()
      setMode('voice')
      send(task.text, { spoken: true })
      return true
    }
    if (run()) return undefined
    const timer = setInterval(() => { if (run()) clearInterval(timer) }, 1500)
    return () => clearInterval(timer)
  }, [task]) // eslint-disable-line react-hooks/exhaustive-deps
  // the quick actions on the start screen
  const briefing = () => { setMode('voice'); send(t('briefingAsk'), { spoken: true }) }

  const dropLastExchange = (ms) => {
    let i = ms.length
    if (ms[i - 1]?.role === 'assistant') i--
    if (ms[i - 1]?.role === 'user') i--
    return ms.slice(0, i)
  }

  // The user really talks over Simon: his answer stops. continuing: they had only paused (he had just begun),
  // so what they say now completes the question before; otherwise he knows how much of his answer they heard.
  const cutIn = ({ continuing, replay }) => {
    const ts = talkState.current
    duck(false)
    if (replay) { // a replayed answer: simply stop it
      if (!ts.replay) return
      ++turnRef.current
      stopSpeaking()
      ts.replay = false
      ts.speakingSince = 0
      setSpoken(null)
      return
    }
    if (!(busyRef.current || ts.speakingSince)) return // the answer had ended meanwhile: this is a new question
    ++turnRef.current // the answer that is cut off must not change the state any more
    // the server works answers out on its own (they go on when the app is closed): this one stops on purpose
    if (busyRef.current && convRef.current) api(`/chat/cancel?conversation_id=${convRef.current}`, { method: 'POST' }).catch(() => {})
    abortRef.current?.abort()
    abortRef.current = null
    markBusy(false)
    stopSpeaking()
    setSpoken(null)
    if (continuing) {
      ts.parts = [ts.lastQuestion, ...ts.parts].filter(Boolean)
      ts.replaceLast = true
      ts.interrupted = ts.lastInterrupted
      setMessages(dropLastExchange)
    } else {
      ts.interrupted = heardRef.current
      ts.replaceLast = false
      setMessages((ms) => {
        const copy = [...ms]
        const i = copy.length - 1
        if (copy[i]?.role === 'assistant') copy[i] = { ...copy[i], interrupted: true, status: null }
        return copy
      })
    }
    ts.speakingSince = 0
    setOrb('listening')
  }

  // The microphone noticed somebody talking. While Simon is audible it may be his own voice coming back from
  // the loudspeaker (phones whose echo cancellation lets it through). He keeps his normal volume (never
  // quieter); after about a second the words so far are written out, and if they are the user's he stops
  // completely at once (checkBarge). Returning false ignores it.
  const userStarts = () => {
    const ts = talkState.current
    clearTimeout(ts.idle)
    if ((ts.replay || ts.speakingSince) && !talkOverOn()) { // taking turns: while Simon speaks, a tap stops him
      if (!ts.ignoredOver) { ts.ignoredOver = true; vlog('sound while Simon speaks: ignored (tap stops him)') }
      return false
    }
    if (!ts.replay && !ts.speakingSince && performance.now() - ts.quietSince < 700) return false // the echo of his last words
    if (ts.replay || ts.speakingSince) {
      vlog('sound while Simon speaks: checking the words')
      // He keeps talking (his own echo from the loudspeaker must never stop him) until the words are checked;
      // if they are the user's he stops completely at once.
      if (!ts.barge) {
        const barge = { replay: ts.replay, continuing: !ts.replay && performance.now() - ts.speakingSince < 2500 }
        ts.barge = barge
        setTimeout(() => checkBarge(barge), MIC.checkOverSimonMs)
      }
      return true
    }
    if (busyRef.current) { vlog('user goes on while Simon thinks: joined to the question'); cutIn({ continuing: true, replay: false }) }
    else vlog('user starts talking')
    setOrb('listening')
    setInterim(t('listeningPh'))
    return true
  }

  // About a second after somebody started talking over Simon: is it the user (he stops at once, and the
  // recording goes on until they pause) or only his own echo (it is dropped and he carries on)?
  const checkBarge = async (barge) => {
    const ts = talkState.current
    if (ts.barge !== barge || !talkRef.current || !(ts.replay || ts.speakingSince)) return // already decided
    const wav = mic.current?.peek?.()
    if (!wav) return
    let text = ''
    try { text = ((await transcribe(wav, speechLang().slice(0, 2))) || '').trim() } catch { return }
    if (ts.barge !== barge || !talkRef.current) return
    const own = realSpeech(text) && userWords(text) ? withoutEcho(text, `${heardRef.current} ${answerRef.current}`) : ''
    if (own) {
      vlog(`the user talks over Simon: "${own}" - he stops`)
      barge.cut = true
      cutIn(barge)
    } else {
      vlog(text ? 'only Simon’s own voice: he carries on' : 'no words: he carries on')
      if (text) mic.current?.learnEcho()
      mic.current?.drop()
      ts.barge = null
    }
  }

  // The user paused: write out what they said, and answer it once they have finished.
  const userSaid = (wav, speechMs) => {
    const ts = talkState.current
    ts.chain = ts.chain.then(async () => {
      if (!talkRef.current) return
      const barge = ts.barge // heard while Simon was audible: perhaps only his echo
      let text = ''
      let failed = false
      if (speechMs >= MIC.minSpeechMs) { // shorter: a cough or a click
        if (!barge && !mic.current?.talking) { setOrb('thinking'); setInterim('') }
        try {
          text = ((await transcribe(wav, speechLang().slice(0, 2))) || '').trim()
        } catch (x) {
          if (x.status === 503) { endTalk(); startListening(); return } // no speech-to-text on this server
          failed = true
        }
      }
      if (!talkRef.current) return
      vlog(`heard (${Math.round(speechMs)} ms): "${text || (failed ? 'speech-to-text failed' : '-')}"`)
      if (!barge && text && performance.now() - ts.quietSince < 4000 + speechMs
          && echoOfAnswer(text, `${heardRef.current} ${answerRef.current}`)) {
        vlog('that was the end of Simon’s own answer: ignored')
        if (!busyRef.current && !ts.speakingSince) setOrb('listening')
        setInterim('')
        armClose()
        return
      }
      if (barge) {
        ts.barge = null
        const own = realSpeech(text) && (barge.cut || userWords(text)) ? withoutEcho(text, `${heardRef.current} ${answerRef.current}`) : ''
        if (barge.cut) text = own || text // he already stopped for it: what they said is the question
        else {
          vlog(own ? `the user talks over Simon: "${own}"` : 'only Simon’s own voice: he carries on')
          if (!own) { // only Simon's own voice (or a noise): he simply carries on
            if (text) mic.current?.learnEcho()
            armClose()
            return
          }
          cutIn(barge)
          text = own
        }
      }
      if (realSpeech(text)) ts.parts.push(text)
      if (mic.current?.talking) return // they are talking again: wait for the rest
      if (!ts.parts.length) { // only a noise (or not understood)
        setInterim(failed ? t('notHeard') : '')
        if (!busyRef.current && !ts.speakingSince) setOrb('listening')
        armClose()
        return
      }
      const question = ts.parts.join(' ')
      const opts = { spoken: true, interrupted: ts.interrupted, replaceLast: ts.replaceLast }
      ts.parts = []
      ts.interrupted = null
      ts.replaceLast = false
      ts.lastInterrupted = opts.interrupted
      setInterim('')
      if (busyRef.current) { ++turnRef.current; abortRef.current?.abort(); abortRef.current = null; markBusy(false); stopSpeaking() }
      vlog(`asks Simon: "${question}"${opts.replaceLast ? ' (completes the last question)' : ''}`)
      send(question, opts)
    })
  }

  // One question by voice, the browser's way (only where the conversation microphone is not available)
  const startListening = async () => {
    stopSpeaking()
    unlockAudio()
    setOrb('listening')
    setInterim('')
    setMode('voice')
    try {
      listener.current = listen(speechLang(), { onInterim: setInterim })
      const text = await listener.current.promise
      setInterim('')
      listener.current = null
      if (text) return send(text, { spoken: true })
    } catch (x) {
      listener.current = null
      setInterim('')
      setMessages((ms) => [...ms, { role: 'assistant', content: '', error: /not-allowed|notallowed|denied|permission/i.test(x.message) ? t('micDenied') : t('mic', { m: x.message }), tools: [], cards: [] }])
    }
    setOrb('idle')
  }

  /* The mic in the composer: dictation, like the microphone on a phone keyboard. Every pause writes the
     words into the message box; nothing is sent until the user presses send. Tap again to finish. */
  const stopDictation = () => {
    const d = dictation.current
    dictation.current = null
    setDictating(false)
    if (!d) return
    clearTimeout(d.idle)
    d.mic?.finish() // what was said last is still written out
    d.mic?.close()
    d.listen?.stop()
  }

  const addText = (text) => setInput((v) => (v.trim() ? `${v.trimEnd()} ${text}` : text))

  const toggleDictation = async () => {
    if (dictation.current) { stopDictation(); return }
    if (talkRef.current) endTalk()
    stopSpeaking()
    unlockAudio()
    const d = { mic: null, listen: null, idle: null, chain: Promise.resolve() }
    dictation.current = d
    setDictating(true)
    const quiet = () => { // nobody talks for half a minute: stop
      clearTimeout(d.idle)
      d.idle = setTimeout(() => { if (dictation.current === d) stopDictation() }, 30000)
    }
    const browserWay = async () => { // without the server's speech-to-text: the browser's own recognition
      let base = null
      const join = (b, x) => (b.trim() ? `${b.trimEnd()} ${x}` : x)
      d.listen = listen(speechLang(), { onInterim: (x) => setInput((v) => { if (base === null) base = v; return join(base, x) }) })
      try {
        const text = await d.listen.promise
        if (text) setInput((v) => join(base ?? v, text))
      } catch { /* no microphone */ }
      if (dictation.current === d) { dictation.current = null; setDictating(false) }
    }
    if (micSupported()) {
      const m = await openMic({
        onSpeech: () => { quiet(); return true },
        onUtterance: (wav, ms) => {
          if (ms < MIC.minSpeechMs) return
          d.chain = d.chain.then(async () => {
            try {
              const text = ((await transcribe(wav, speechLang().slice(0, 2))) || '').trim()
              if (realSpeech(text)) addText(text)
            } catch (x) {
              if (x.status === 503 && dictation.current === d) { d.mic?.close(); d.mic = null; browserWay() }
            }
          })
        },
      })
      if (dictation.current !== d) { m?.close(); return }
      if (m) { d.mic = m; quiet(); return }
    }
    browserWay()
  }

  const micClick = () => {
    if (dictation.current) stopDictation()
    const ts = talkState.current
    if (talkRef.current && (ts.speakingSince || ts.replay)) { // Simon speaks: the tap stops him, he listens again
      vlog('tap: Simon stops and listens')
      cutIn({ continuing: false, replay: ts.replay })
      if (ts.speakingSince === 0) ts.quietSince = performance.now()
      setInterim('')
      setOrb(restState())
      return
    }
    if (talkRef.current) { endTalk(); stopSpeaking(); return } // tap while he listens: the conversation ends
    if (listener.current) { listener.current.stop(); return }
    if (orb === 'speaking') { stopSpeaking(); setOrb(busy ? 'thinking' : 'idle'); return }
    startTalk()
  }

  // Ask the last question again: the failed answer is replaced, the server re-uses the saved question.
  const retry = () => {
    if (busy) return
    setMessages((ms) => ms.slice(0, -1))
    send(null)
  }

  const speakAgain = async (text) => {
    if (busy) return
    unlockAudio()
    const turn = ++turnRef.current
    const ts = talkState.current
    ts.replay = true
    answerRef.current = text
    setOrb('thinking')
    let said = ''
    await speak(text, speechLang(), {
      onStart: () => { ts.speakingSince = performance.now(); setOrb('speaking') },
      onSentence: (piece) => {
        const from = said ? said.length + 1 : 0
        said = said ? `${said} ${piece}` : piece
        setSpoken({ all: said, from, at: performance.now() })
      },
    })
    if (turnRef.current !== turn) return
    ts.replay = false
    if (ts.speakingSince) ts.quietSince = performance.now()
    ts.speakingSince = 0
    setSpoken(null)
    setOrb(restState())
  }

  const decide = async (msgIndex, actionId, verdict) => {
    try {
      const res = await api(`/actions/${actionId}/${verdict}`, { method: 'POST' })
      setMessages((ms) => ms.map((m, i) => i !== msgIndex ? m : {
        ...m, cards: m.cards.map((c) => c.type === 'approval' && c.action.id === actionId
          ? { ...c, action: { ...c.action, status: res.status, result: res.result } } : c),
      }))
    } catch (x) { alert(x.message) }
  }

  const submit = (e) => {
    e?.preventDefault()
    const text = input.trim()
    const ready = attached.filter((a) => a.state === 'ok')
    if (attached.some((a) => a.state === 'up')) return // still uploading
    const message = text || (ready.length ? t('fileOnly') : '')
    if (!message || busy) return
    if (dictation.current) stopDictation()
    setInput('')
    setAttached([])
    if (!talkRef.current) setMode('text') // typing in a running conversation keeps the voice view
    send(message, { files: ready.map((a) => ({ id: a.id, name: a.name, kind: a.kind, preview: a.preview })) })
  }

  const onKey = (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) { e.preventDefault(); submit() }
  }

  const empty = messages.length === 0
  const voiceMode = !empty && mode === 'voice'
  const hint = orb === 'speaking' && !talkOverOn() ? t('h_speakingTap') : t(`h_${orb}`)
  const lastAi = [...messages].reverse().find((m) => m.role === 'assistant')
  const voiceView = mode === 'voice' // the large sphere with the text box (also before the first question)
  const greetText = `${greeting()}${me?.display_name ? `, ${me.display_name}` : ''}. ${t('online2')}`
  // voice mode: a picture Simon just created is shown where the sphere is (× brings the sphere back)
  const picture = voiceView && !empty ? lastAi?.cards?.find((c) => c.type === 'image') : null
  const video = voiceView && !empty ? lastAi?.cards?.find((c) => c.type === 'video') : null
  const showVideo = video && video.id !== hiddenPic
  const showPic = !showVideo && picture && picture.url !== hiddenPic
  // everything else Simon shows (a chart, pictures from the internet, links, a file, the weather, an approval ...)
  // opens in a window where the sphere is, right in voice mode; the X brings the sphere back
  const shownCards = voiceView && !empty ? (lastAi?.cards || []).filter((c) => !['image', 'video', 'prompt'].includes(c.type)) : []
  const cardsKey = lastAi ? `cards-${lastAi.id || lastAi.created_at}` : ''
  const showCards = !showVideo && !showPic && shownCards.length > 0 && cardsKey !== hiddenPic
  const inTopBar = phone && !(empty || voiceMode)
  const miniStatus = (
    <div className="mini-status">
      <div className="states" role="status" aria-label={t(`s_${orb}`)}><span className={`on ${orb}`}>{t(`s_${orb}`)}</span></div>
    </div>
  )
  const canSend = !!input.trim() || attached.some((a) => a.state === 'ok')

  // files a valuable answer (with its question) into the knowledge wiki
  const toWiki = async (i, m) => {
    const patch = (p) => setMessages((all) => all.map((x, k) => (k === i ? { ...x, ...p } : x)))
    patch({ wiki: 'busy', wikiError: null })
    try {
      const r = await api('/wiki/answer', { method: 'POST', body: { message_id: m.id, language: currentLang() } })
      patch({ wiki: r.pages?.length ? 'done' : '', wikiError: r.pages?.length ? null : t('wNothing'),
              cards: r.pages?.length ? [...(m.cards || []), { type: 'wiki', pages: r.pages }] : m.cards })
    } catch (x) { patch({ wiki: '', wikiError: x.message }) }
  }

  // the round button on the right of the composer: send (when there is text), else switch voice <-> text
  const toVoice = () => { setMode('voice'); if (!talkRef.current) startTalk() }
  const toText = () => { setMode('text'); if (talkRef.current) endTalk() }

  return (
    <div className={empty || voiceMode ? 'core welcome' : 'core live'}>
      <div className="core-body">
        {inTopBar ? (slot && createPortal(miniStatus, slot)) : (
        <section className="reactor-stage" aria-label="Simon">
          {showVideo ? ( /* a video Simon is making: shown where the sphere is */
            <div className="pic-stage video-stage">
              <VideoStudio card={video} compact />
              <div className="pic-actions">
                <button type="button" className="cbtn" onClick={() => setHiddenPic(video.id)} aria-label={t('backToSphere')} title={t('backToSphere')}>
                  <Icon name="x" size={22} />
                </button>
              </div>
            </div>
          ) : showCards ? (
            <div className="pic-stage card-stage">
              <div className={shownCards.length === 1 && ['gallery', 'videos', 'web'].includes(shownCards[0].type) ? 'card-window fit' : 'card-window'}>
                {shownCards.map((c, k) => <Card key={k} card={c} big onDecide={(id, v) => decide(messages.lastIndexOf(lastAi), id, v)} />)}
              </div>
              <div className="pic-actions">
                <button type="button" className="cbtn" onClick={() => setHiddenPic(cardsKey)} aria-label={t('backToSphere')} title={t('backToSphere')}>
                  <Icon name="x" size={22} />
                </button>
              </div>
            </div>
          ) : showPic ? (
            <div className="pic-stage">
              <ZoomImage className="pic-frame" src={picture.url} alt={picture.prompt || ''} />
              <div className="pic-actions">
                <DownloadButton className="cbtn" url={picture.url} size={22} />
                <button type="button" className="cbtn" onClick={() => setHiddenPic(picture.url)} aria-label={t('backToSphere')} title={t('backToSphere')}>
                  <Icon name="x" size={22} />
                </button>
              </div>
            </div>
          ) : (
            <button className="reactor-frame" onClick={micClick} aria-label={hint} title={hint}>
              <Sphere state={orb} />
            </button>
          )}
          <div className="stage-text">
            {(empty || voiceView) && <p className="core-name" aria-hidden="true">SIMON</p>}
            <div className="pill-row">
              <div className="states" role="status" aria-label={t(`s_${orb}`)}>
                {STATES.map((s) => <span key={s} className={s === orb ? `on ${s}` : ''}>{t(`s_${s}`)}</span>)}
              </div>
            </div>
            {voiceView ? (
              <VoiceStrip messages={messages} orb={orb} interim={interim} spoken={spoken} hint={hint}
                          greet={empty ? greetText : ''} lines={sideways ? 2 : (menuFolded && narrow) || !roomy ? 1 : 3} onOpenText={toText}
                          cardsShown={showCards} onShowCards={() => setHiddenPic(null)} />
            ) : null}
            {voiceView && empty ? (
              <p className="welcome-sub">{t('welcomeSub2')}</p>
            ) : empty ? (
              <>
                <h1 className="welcome-title">{greeting()}{me?.display_name ? `, ${me.display_name}` : ''}. <span>{t('online2')}</span></h1>
                <p className="welcome-sub">{t('welcomeSub2')}</p>
              </>
            ) : null}
          </div>
        </section>
        )}

        <div className="scroll" ref={scroller} onScroll={onThreadScroll}>
          {voiceMode || empty ? null : (
            <div className="thread">
              {messages.map((m, i) => m.role === 'user' ? (
                <div key={m.id || i} className="msg-user">
                  <span className="msg-label">{t('you')} · {timeOf(m)}{m.content && <CopyIcon text={m.content} />}</span>
                  {m.files?.length > 0 && (
                    <div className="msg-files">
                      {m.files.map((f) => (f.preview
                        ? <img key={f.id} className="msg-thumb" src={f.preview} alt={f.name} />
                        : <span key={f.id} className="attach-chip ok"><Icon name={f.kind === 'image' ? 'image' : 'file'} size={15} /><span>{f.name}</span></span>))}
                    </div>
                  )}
                  <p>{m.content}</p>
                </div>
              ) : (
                <article key={m.id || i} className="msg-ai">
                  <header className="meta">
                    <span className="meta-name">Simon</span><span>{timeOf(m)}</span>
                    {m.provider && <span>{t('via', { p: m.provider })}</span>}
                    {m.interrupted && <span className="cut-tag">{t('interrupted')}</span>}
                    <span className="grow" />
                    {m.content && m.id && !(busy && i === messages.length - 1) && (
                      <button className={`replay wiki-save ${m.wiki || ''}`} onClick={() => toWiki(i, m)} disabled={m.wiki === 'busy' || m.wiki === 'done'}
                              aria-label={t('wSaveAnswer')} title={m.wiki === 'done' ? t('wSavedCard') : m.wikiError || t('wSaveAnswer')}>
                        {m.wiki === 'busy' ? <span className="spin" /> : <Icon name={m.wiki === 'done' ? 'check' : 'memory'} size={15} />}
                      </button>
                    )}
                    {m.content && !(busy && i === messages.length - 1) && <CopyIcon text={m.content} />}
                    {m.content && !(busy && i === messages.length - 1) && (
                      <button className="replay" onClick={() => speakAgain(m.content)} aria-label={t('readAloudLong')} title={t('readAloud')}>
                        <Icon name="speaker" size={15} />
                      </button>
                    )}
                  </header>
                  {m.tools?.length > 0 && (
                    <ul className="toollog">
                      {m.tools.map((x) => (
                        <li key={x.name} className={x.status}>
                          <span className="tick" />{toolLabel(x.name)}
                          <span className="toolstate">{x.status === 'running' ? t('running') : x.status === 'error' ? t('failed') : t('finished')}</span>
                        </li>
                      ))}
                    </ul>
                  )}
                  {/* charts and routes come before the answer (it refers to them), approvals after it */}
                  {m.cards?.map((c, k) => c.type !== 'approval' && <Card key={k} card={c} />)}
                  {m.content && <div className="prose">{renderText(m.content)}</div>}
                  {m.cards?.map((c, k) => c.type === 'approval' && <Card key={k} card={c} onDecide={(id, v) => decide(i, id, v)} />)}
                  {m.paid && (
                    <div className="ticket warn">
                      <div className="ticket-head"><span>{t('paidNeeded')}</span><span>{t('approval')}</span></div>
                      <p className="ticket-body">{t('paidBody', { provider: m.paid.provider, model: m.paid.model })}</p>
                      <p className="ticket-note">{t('cost', { c: m.paid.cost_note })}</p>
                      <div className="ticket-actions">
                        <button className="btn primary" onClick={() => send(null, { allowPaid: true })}>{t('usePaid')}</button>
                        <button className="btn ghost" onClick={() => patchLast((x) => ({ ...x, paid: null }))}>{t('notNow')}</button>
                      </div>
                    </div>
                  )}
                  {m.error && (
                    <div className="msg-error" role="alert">
                      <Icon name="warn" size={16} />
                      <p className="grow">{m.error}</p>
                      {m.retryable && i === messages.length - 1 && !busy && <RetryButton seconds={m.retryAfter} onRetry={retry} />}
                    </div>
                  )}
                  {!m.content && !m.error && !m.paid && busy && i === messages.length - 1 && (
                    <p className="thinking">{m.status || t('thinking')}<span className="dots"><i /><i /><i /></span></p>
                  )}
                </article>
              ))}
              {interim && <div className="msg-user interim"><span className="msg-label">{t('you')} · {t('live')}</span><p>{interim}</p></div>}
              <div ref={bottom} className="thread-end" />
            </div>
          )}
          {away && !voiceMode && !empty && (
            <button type="button" className="to-latest" onClick={() => toLatest(true)} aria-label={t('toLatest')} title={t('toLatest')}>
              <Icon name="arrowDown" size={20} />
            </button>
          )}
        </div>
      </div>

      <form className="composer" onSubmit={submit}>
        {empty && !busy && ( /* the start screen: Simon's three prompts, one tap each */
          <PromptPills prompts={prompts} onOpen={setEditing} />
        )}
        <div className="composer-box">
          {attached.length > 0 && (
            <div className="attach-row">
              {attached.map((a) => (
                <span key={a.key} className={`attach-chip ${a.state}`} title={a.note || a.name}>
                  {a.preview ? <img className="chip-thumb" src={a.preview} alt="" /> : <Icon name={a.kind === 'image' ? 'image' : 'file'} size={15} />}
                  <span>{a.name}</span>
                  {a.state === 'up' && <i className="spin" aria-label={t('uploading')} />}
                  <button type="button" onClick={() => setAttached((x) => x.filter((y) => y.key !== a.key))} aria-label={t('removeFile')} title={t('removeFile')}>
                    <Icon name="x" size={13} />
                  </button>
                </span>
              ))}
            </div>
          )}
          <textarea ref={textarea} rows={1} value={input} onChange={(e) => setInput(e.target.value)} onKeyDown={onKey}
                    placeholder={dictating ? t('dictatingPh') : orb === 'listening' ? t('listeningPh') : t('placeholder')} aria-label={t('message')} />
          <div className="composer-row" onMouseDown={(e) => { if (e.target.closest('button') && document.activeElement === textarea.current) e.preventDefault() }}>
            <button type="button" className="cbtn attach" onClick={() => fileInput.current?.click()} aria-label={t('attach')} title={t('attach')}>
              <Icon name="plus" size={22} />
            </button>
            <input ref={fileInput} type="file" multiple hidden onChange={onFiles}
                   accept=".pdf,.docx,.txt,.md,.csv,.json,.html,.xml,.log,image/*,text/*" />
            <button type="button" className={looking ? 'cbtn cam on' : 'cbtn cam'} onClick={() => setLooking((v) => !v)}
                    aria-pressed={looking} aria-label={looking ? t('lookClose') : t('look')} title={looking ? t('lookClose') : t('look')}>
              <Icon name="camera" size={22} />
            </button>
            <PresetsChip prompts={prompts} onOpen={setEditing} />
            <span className="grow" />
            {(voiceView || talk || muted) && ( /* Simon's listening: mute / unmute */
              <button type="button" className={muted ? 'cbtn muted' : 'cbtn'} onClick={toggleMute}
                      aria-label={muted ? t('unmute') : t('mute')} aria-pressed={muted} title={muted ? t('unmute') : t('mute')}>
                <Icon name="micOff" size={22} />
              </button>
            )}
            <button type="button" className={dictating ? 'cbtn rec' : 'cbtn'} onClick={toggleDictation}
                    aria-label={dictating ? t('dictateStop') : t('dictate')} title={dictating ? t('dictateStop') : t('dictate')}>
              <Icon name={dictating ? 'check' : 'mic'} size={22} />
            </button>
            {canSend ? (
              <button className="send" disabled={busy} aria-label={t('send')} title={t('send')}><Icon name="arrowUp" size={22} /></button>
            ) : voiceMode || (empty && mode === 'voice') ? (
              <button type="button" className="cbtn mode" onClick={toText} aria-label={t('toText')} title={t('toText')}>
                <Icon name="chatText" size={22} />
              </button>
            ) : (
              <button type="button" className="cbtn mode" onClick={toVoice} aria-label={t('toVoice')} title={t('toVoice')}>
                <Icon name="wave" size={22} />
              </button>
            )}
          </div>
        </div>
      </form>
      {looking && <Look ref={lookRef} busy={busy} onAsk={lookAsk} onClose={() => setLooking(false)} />}
      {interp && <Interpreter source={interp.source} target={interp.target} onClose={() => setInterp(null)} />}
      {editing && (
        <PromptEditor kind={editing} prompts={prompts} convId={convId} onClose={() => setEditing(null)}
                      onSaved={(r) => {
                        setPrompts({ setup: r.setup, personality: r.personality, behavior: r.behavior })
                        if (r.conversation_id && r.conversation_id !== convRef.current) { // a Session Setup started the chat
                          skipLoad.current = true
                          convRef.current = r.conversation_id
                          setConvId(r.conversation_id)
                          onChanged?.()
                        }
                      }} />
      )}
    </div>
  )
}

/** Words heard while Simon talks count as the user's only if they are more than a stray word (speech
    recognition makes up "Danke." or "Vielen Dank." from his echo or from silence), or a clear stop word. */
function userWords(text) {
  const words = (text || '').toLowerCase().replace(/[^\p{L}\p{N}\s]/gu, ' ').split(/\s+/).filter(Boolean)
  if (/^(stop+|stopp+|halt|warte|wait|simon|moment|nein|no|hör auf|hey)$/.test(words.join(' '))) return true
  if (words.length < 2) return false
  return !/^(vielen dank|danke schön|danke sehr|thank you|thanks a lot|bis zum nächsten mal|tschüss zusammen)$/.test(words.join(' '))
}

const speakable = (text) => (text || '').replace(/\|/g, ' ').replace(/[*_#>`]/g, '').replace(/\s+/g, ' ').trim()

/** The text from a word boundary near `from` (with "… " in front when it does not start at the beginning). */
function windowFrom(text, from) {
  if (from <= 0) return text
  const cut = text.lastIndexOf(' ', from)
  return cut <= 0 ? text : `… ${text.slice(cut + 1)}`
}

/**
 * Voice mode: under the large sphere, your last words (one line) and what Simon is saying (one or three
 * lines). The lines have a fixed height, so nothing moves while the text changes. While Simon speaks
 * the window follows his voice (estimated from his speaking pace); afterwards it shows the end of his answer.
 */
function VoiceStrip({ messages, orb, interim, spoken, hint, greet, lines, onOpenText, cardsShown, onShowCards }) {
  const box = useRef(null)
  const [perLine, setPerLine] = useState(40) // characters that fit in one line
  const [, tick] = useState(0)
  useEffect(() => {
    const el = box.current
    if (!el) return undefined
    const measure = () => {
      const p = el.querySelector('.vs-simon')
      const size = p ? parseFloat(getComputedStyle(p).fontSize) : 18
      setPerLine(Math.max(16, Math.floor((p?.clientWidth || el.clientWidth) / (size * 0.52))))
    }
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [])
  useEffect(() => { // move the window along while he speaks
    if (orb !== 'speaking' || !spoken) return undefined
    const timer = setInterval(() => tick((n) => n + 1), 250)
    return () => clearInterval(timer)
  }, [orb, spoken])

  const lastUser = [...messages].reverse().find((m) => m.role === 'user')
  const lastAi = [...messages].reverse().find((m) => m.role === 'assistant')
  let simon = ''
  if (orb === 'speaking' && spoken) {
    const pace = 14 * ((voicePrefs().speed || 0.9) / 0.9) // characters per second
    const piece = spoken.all.length - spoken.from
    const at = spoken.from + Math.min(piece, ((performance.now() - spoken.at) / 1000) * pace)
    // start at the beginning of this piece; once he has said more than half of what fits, move along with him
    simon = windowFrom(spoken.all, Math.max(spoken.from, Math.floor(at - perLine * lines * 0.45)))
  } else if (orb === 'thinking') simon = lastAi?.status || t('thinking')
  else if (lastAi?.error) simon = lastAi.error
  else if (greet) simon = greet
  else if (lastAi?.content) {
    const all = speakable(lastAi.content)
    simon = windowFrom(all, all.length - Math.floor(perLine * lines * 0.85))
  }
  const pending = lastAi?.cards?.some((c) => c.type === 'approval' && c.action?.status === 'pending')
  const cards = (lastAi?.cards || []).filter((c) => !['image', 'video', 'prompt'].includes(c.type)) // those are shown above
  // something to look at in the text mode (a chart, a file, an approval ...): once Simon has finished speaking,
  // his line asks whether to see it, with a bold link that opens the text mode
  const kind = pending ? 'Approval' : cards.some((c) => c.type === 'chart') ? 'Chart'
    : cards.some((c) => c.type === 'file') ? 'File' : cards.length ? 'Other' : ''
  // the window above already shows it; only when it was closed does the line offer to show it again
  const offer = kind && !cardsShown && orb !== 'speaking' && orb !== 'thinking' && !lastAi?.error && !interim
  return (
    <div ref={box} className={`voice-strip lines-${lines}${greet && !lastUser ? ' greet' : ''}`} aria-live="polite">
      <p className={interim ? 'vs-user live' : 'vs-user'}>{interim || lastUser?.content || ' '}</p>
      {offer ? (
        <p className="vs-simon vs-offer">
          {t(`see${kind}Before`)}
          <button type="button" className={pending ? 'vs-link pending' : 'vs-link'} onClick={onShowCards || onOpenText}>{t(`see${kind}`)}</button>
          {t(`see${kind}After`)}
        </p>
      ) : <p className="vs-simon">{simon || hint}</p>}
    </div>
  )
}

/** The voice chip in the composer: the chosen voice; it opens the voice list and the speaking pace. */
function VoiceChip({ voices, onPreview }) {
  const [lang] = useLang()
  const [prefs, setPrefs] = useState(voicePrefs)
  const [open, setOpen] = useState(false)
  const wrap = useRef(null)
  useEffect(() => {
    if (!open) return undefined
    const away = (e) => { if (!wrap.current?.contains(e.target)) setOpen(false) }
    const esc = (e) => { if (e.key === 'Escape') setOpen(false) }
    document.addEventListener('pointerdown', away)
    document.addEventListener('keydown', esc)
    return () => { document.removeEventListener('pointerdown', away); document.removeEventListener('keydown', esc) }
  }, [open])
  const list = voices?.[lang] || []
  if (!list.length) return null
  const has = (key) => list.some((v) => v.key === key)
  // the administrator's default voice may not be offered (e.g. no Fish Audio key): then the first one
  const voice = has(prefs[lang]) ? prefs[lang] : has(voices[`default_${lang}`]) ? voices[`default_${lang}`] : list[0].key
  const speed = voices.speeds.includes(prefs.speed) ? prefs.speed : voices.default_speed
  const change = (patch) => { setPrefs(setVoicePrefs(patch)); onPreview() }
  const speedNames = [t('speedCalm'), t('speedNormal'), t('speedBrisk')]
  const current = list.find((v) => v.key === voice)
  return (
    <div className="voice-chip-wrap" ref={wrap}>
      <button type="button" className="voice-chip" onClick={() => setOpen(!open)} aria-expanded={open}
              aria-label={`${t('voiceLabel')}: ${current?.name}`} title={t('voiceLabel')}>
        <Icon name="speaker" size={22} className="vc-ic" /><span>{t('voiceChip')}</span><Icon name={open ? 'chevDown' : 'chevUp'} size={13} className="vc-chev" />
      </button>
      {open && (
        <div className="voice-menu" role="dialog" aria-label={t('voiceLabel')}>
          <p className="vm-title">{t('voiceLabel')}</p>
          <div className="vm-list">
            {list.map((v) => (
              <button type="button" key={v.key} className={v.key === voice ? 'on' : ''} onClick={() => change({ [lang]: v.key })}>
                {v.name}{v.fish ? '' : <small> · {t('standardVoice')}</small>}
              </button>
            ))}
          </div>
          <p className="vm-title">{t('speedLabel')}</p>
          <div className="vm-speeds">
            {voices.speeds.map((s, i) => (
              <button type="button" key={s} className={s === speed ? 'on' : ''} onClick={() => change({ speed: s })}>{speedNames[i] || s}</button>
            ))}
          </div>
        </div>
      )}
    </div>
  )
}

/** "Try again" — counts down first while a free usage limit resets. */
function RetryButton({ seconds, onRetry }) {
  const [left, setLeft] = useState(Math.ceil(seconds || 0))
  useEffect(() => {
    if (left <= 0) return undefined
    const timer = setTimeout(() => setLeft((s) => s - 1), 1000)
    return () => clearTimeout(timer)
  }, [left])
  return (
    <button className="btn small" onClick={onRetry} disabled={left > 0}>
      <Icon name="history" size={14} /> {left > 0 ? t('retryIn', { s: left }) : t('retry')}
    </button>
  )
}

/** Big photos are made smaller before they are sent (faster, and vision models accept them). */
async function shrinkImage(file) {
  if (file.type === 'image/gif' || typeof createImageBitmap !== 'function') return file
  try {
    const bmp = await createImageBitmap(file)
    const k = Math.min(1, 1600 / Math.max(bmp.width, bmp.height))
    if (k === 1 && file.size < 1_500_000) return file
    const c = document.createElement('canvas')
    c.width = Math.round(bmp.width * k)
    c.height = Math.round(bmp.height * k)
    c.getContext('2d').drawImage(bmp, 0, 0, c.width, c.height)
    const blob = await new Promise((resolve) => c.toBlob(resolve, 'image/jpeg', 0.86))
    return blob ? new File([blob], file.name.replace(/\.[^.]+$/, '') + '.jpg', { type: 'image/jpeg' }) : file
  } catch { return file } // e.g. a format the browser cannot open: sent as it is
}

/** Copies text; true when it worked. */
async function copyText(text) {
  try { await navigator.clipboard.writeText(text); return true } catch { return false }
}

/** The small copy icon on every message in text mode. */
function CopyIcon({ text }) {
  const [done, setDone] = useState(false)
  return (
    <button type="button" className={done ? 'replay copied' : 'replay'} aria-label={done ? t('copied') : t('copyText')} title={done ? t('copied') : t('copyText')}
            onClick={async () => { if (await copyText(text)) { setDone(true); setTimeout(() => setDone(false), 1600) } }}>
      <Icon name={done ? 'check' : 'copy'} size={15} />
    </button>
  )
}

function CopyButton({ text, className = 'btn small' }) {
  const [done, setDone] = useState(false)
  return (
    <button type="button" className={className} onClick={async () => { if (await copyText(text)) { setDone(true); setTimeout(() => setDone(false), 1600) } }}>
      <Icon name={done ? 'check' : 'file'} size={14} /> {done ? t('copied') : t('copy')}
    </button>
  )
}

/** An e-mail Simon drafted: can be edited here, then sent from the user's own mail app (nothing is sent by Simon). */
function EmailCard({ card }) {
  const [mail, setMail] = useState({ to: card.to || '', subject: card.subject || '', body: card.body || '' })
  const set = (k) => (e) => setMail((m) => ({ ...m, [k]: e.target.value }))
  const q = (o) => Object.entries(o).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join('&')
  const mailto = `mailto:${mail.to.split(',').map((a) => encodeURIComponent(a.trim()).replace(/%40/g, '@')).join(',')}?${q({ subject: mail.subject, body: mail.body })}`
  const gmail = `https://mail.google.com/mail/?view=cm&fs=1&${q({ to: mail.to, su: mail.subject, body: mail.body })}`
  const outlook = `https://outlook.live.com/mail/0/deeplink/compose?${q({ to: mail.to, subject: mail.subject, body: mail.body })}`
  return (
    <div className="toolcard emailcard">
      <header><Icon name="mail" size={18} /><b>{t('emailDraft')}</b></header>
      <label><span>{t('emailTo')}</span><input value={mail.to} onChange={set('to')} placeholder="name@example.com" /></label>
      <label><span>{t('emailSubject')}</span><input value={mail.subject} onChange={set('subject')} /></label>
      <textarea value={mail.body} onChange={set('body')} rows={Math.min(14, Math.max(5, mail.body.split('\n').length + 1))} aria-label={t('emailBody')} />
      <div className="toolcard-actions">
        <a className="btn primary small" href={mailto}><Icon name="mail" size={14} /> {t('emailSend')}</a>
        <a className="btn small" href={gmail} target="_blank" rel="noreferrer">Gmail</a>
        <a className="btn small" href={outlook} target="_blank" rel="noreferrer">Outlook</a>
        <CopyButton text={`${mail.subject}\n\n${mail.body}`} />
      </div>
    </div>
  )
}

/** An appointment: add it to Google Calendar, Outlook or the phone's calendar (.ics file). */
function EventCard({ card }) {
  const start = new Date(card.start)
  const end = new Date(card.end)
  const utc = (d) => d.toISOString().replace(/[-:]/g, '').replace(/\.\d{3}/, '')
  const q = (o) => Object.entries(o).filter(([, v]) => v).map(([k, v]) => `${k}=${encodeURIComponent(v)}`).join('&')
  const google = `https://calendar.google.com/calendar/render?${q({ action: 'TEMPLATE', text: card.title, dates: `${utc(start)}/${utc(end)}`, details: card.details, location: card.location })}`
  const outlook = `https://outlook.live.com/calendar/0/deeplink/compose?${q({ path: '/calendar/action/compose', rru: 'addevent', subject: card.title, startdt: start.toISOString(), enddt: end.toISOString(), location: card.location, body: card.details })}`
  const ics = () => {
    const esc = (s) => (s || '').replace(/[\\;,]/g, (c) => `\\${c}`).replace(/\n/g, '\\n')
    const text = ['BEGIN:VCALENDAR', 'VERSION:2.0', 'PRODID:-//SIMON//EN', 'BEGIN:VEVENT', `UID:${utc(start)}-${Math.random().toString(36).slice(2)}@simon`,
      `DTSTAMP:${utc(new Date())}`, `DTSTART:${utc(start)}`, `DTEND:${utc(end)}`, `SUMMARY:${esc(card.title)}`,
      ...(card.location ? [`LOCATION:${esc(card.location)}`] : []), ...(card.details ? [`DESCRIPTION:${esc(card.details)}`] : []),
      'BEGIN:VALARM', 'TRIGGER:-PT15M', 'ACTION:DISPLAY', `DESCRIPTION:${esc(card.title)}`, 'END:VALARM', 'END:VEVENT', 'END:VCALENDAR'].join('\r\n')
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob([text], { type: 'text/calendar' }))
    a.download = `${card.title.replace(/[^\p{L}\p{N}]+/gu, '-').slice(0, 40) || 'event'}.ics`
    a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 2000)
  }
  const zone = (() => { try { return Intl.DateTimeFormat(undefined, { timeZone: card.timezone }) && card.timezone } catch { return undefined } })()
  const day = start.toLocaleDateString(locale(), { weekday: 'long', day: 'numeric', month: 'long', year: 'numeric', timeZone: zone })
  const time = (d) => d.toLocaleTimeString(locale(), { hour: '2-digit', minute: '2-digit', timeZone: zone })
  return (
    <div className="toolcard eventcard">
      <div className="event-date"><b>{start.toLocaleDateString(locale(), { day: 'numeric', timeZone: zone })}</b><small>{start.toLocaleDateString(locale(), { month: 'short', timeZone: zone })}</small></div>
      <div className="grow">
        <b className="event-title">{card.title}</b>
        <p>{day} · {time(start)}–{time(end)}</p>
        {card.location && <p className="event-place"><Icon name="pin" size={14} /> {card.location}</p>}
        <div className="toolcard-actions">
          <a className="btn primary small" href={google} target="_blank" rel="noreferrer">Google</a>
          <a className="btn small" href={outlook} target="_blank" rel="noreferrer">Outlook</a>
          <button type="button" className="btn small" onClick={ics}><Icon name="arrowDown" size={14} /> {t('eventIcs')}</button>
        </div>
      </div>
    </div>
  )
}

/** A code block in Simon's answer: language, copy button, and a live preview for HTML (sandboxed). */
function CodeBlock({ lang, code }) {
  const [preview, setPreview] = useState(false)
  const html = /^(html|svg|xml)$/i.test(lang) || (!lang && /^\s*<(!doctype|html|svg|div|body)/i.test(code))
  return (
    <div className="codeblock">
      <header>
        <span>{lang || t('code')}</span>
        <span className="grow" />
        {html && <button type="button" className="btn small" onClick={() => setPreview((p) => !p)}><Icon name={preview ? 'x' : 'play'} size={14} /> {preview ? t('codeHide') : t('codePreview')}</button>}
        <CopyButton text={code} />
      </header>
      {preview && <iframe className="code-preview" title={t('codePreview')} sandbox="allow-scripts" srcDoc={code} />}
      <pre><code>{code}</code></pre>
    </div>
  )
}

const fmtBytes = (n) => (n >= 1e6 ? `${(n / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round((n || 0) / 1e3))} KB`)

function Card({ card, onDecide, big = false }) {
  if (card.type === 'chart') return <Chart {...card} />
  if (card.type === 'videos') return <VideosCard card={card} big={big} /> // videos from YouTube: tap = fullscreen
  if (card.type === 'web') return <WebCard card={card} big={big} /> // a web page in Simon's browser window
  if (card.type === 'prompt') { // Simon saved an instruction (Session Setup, Personality or Behavior)
    return (
      <div className="promptcard"><Icon name="check" size={15} />
        <span>{t(card.text ? 'pSavedCard' : 'pClearedCard', { name: promptLabel(card.kind) })}</span>
      </div>
    )
  }
  if (card.type === 'email') return <EmailCard card={card} />
  if (card.type === 'event') return <EventCard card={card} />
  if (card.type === 'video') return <VideoStudio card={card} />
  if (card.type === 'talk') return <TalkCard card={card} />
  if (card.type === 'image') { // a picture Simon created
    return (
      <figure className="imgcard">
        <ZoomImage className="imgcard-open" src={card.url} alt={card.prompt} lazy />
        <figcaption>
          <span className="grow">{card.service}</span>
          <DownloadButton className="btn small" url={card.url} size={14} label />
        </figcaption>
      </figure>
    )
  }
  if (card.type === 'weather') { // the weather now and the next days
    const icon = (c) => (c <= 1 ? 'sun' : c <= 48 ? 'cloud' : c <= 67 || (c >= 80 && c <= 82) ? 'rain' : c <= 77 || c === 85 || c === 86 ? 'snow' : 'storm')
    const day = (d) => new Date(`${d}T12:00`).toLocaleDateString(locale(), { weekday: 'short' })
    return (
      <div className="weathercard">
        <div className="wc-now">
          <span className="wc-icon" aria-hidden="true"><Icon name={icon(card.code)} size={34} /></span>
          <span className="wc-temp">{card.temp}°</span>
          <span className="grow"><b>{card.place}</b><small>{card.conditions} · {t('feels')} {card.feels}° · {card.wind} km/h</small></span>
        </div>
        <div className="wc-days">
          {(card.days || []).map((d) => (
            <div key={d.date}><small>{day(d.date)}</small><Icon name={icon(d.code)} size={20} />
              <b>{d.max}°</b><small>{d.min}°</small><small className="wc-rain">{d.rain ?? 0}%</small></div>
          ))}
        </div>
      </div>
    )
  }
  if (card.type === 'links') { // the sources of a web search: links that open in the browser
    return (
      <ul className="linklist">
        {(card.items || []).map((x) => (
          <li key={x.url}>
            <a href={x.url} target="_blank" rel="noreferrer">
              <span className="grow"><b>{x.title}</b><small>{x.source}</small></span>
              <Icon name="external" size={16} />
            </a>
          </li>
        ))}
      </ul>
    )
  }
  if (card.type === 'gallery') { // pictures found on the internet: open full size inside the app
    const items = card.items || []
    if (items.length === 1) { // "show me a picture": one picture, large and whole
      const x = items[0]
      return (
        <figure className="gallery-one">
          <ZoomImage className="gallery-one-open" src={x.large || x.thumb} full={x.image || x.large || x.thumb} alt={x.title} />
          {x.page && <a href={x.page} target="_blank" rel="noreferrer" title={x.title}>{x.source || t('source')}</a>}
        </figure>
      )
    }
    return (
      <div className={`gallery n${Math.min(items.length, 8)}`}>
        {(card.items || []).map((x, k) => (
          <figure key={k}>
            <ZoomImage className="gallery-open" src={x.thumb} full={x.large || x.thumb} alt={x.title} lazy />
            {x.page && <a href={x.page} target="_blank" rel="noreferrer" title={x.title}>{x.source || t('source')}</a>}
          </figure>
        ))}
      </div>
    )
  }
  if (card.type === 'file') { // a file Simon made (PDF, Word, table ...)
    return (
      <div className="filecard">
        <b className="filecard-ic"><Icon name="file" size={20} /><small>{card.format}</small></b>
        <span className="grow"><b>{card.name}</b><small>{fmtBytes(card.size)}</small></span>
        <DownloadButton className="btn small" url={card.url} name={card.name} size={14} label />
      </div>
    )
  }
  if (card.type === 'wiki') { // Simon wrote or updated wiki pages
    return (
      <div className="wikicard"><b className="tone-ic tone-green"><Icon name="memory" size={18} /></b>
        <span className="grow"><b>{t('wSavedCard')}</b><small>{(card.pages || []).join(' · ')}</small></span>
      </div>
    )
  }
  if (card.type === 'link') {
    return (
      <a className="linkcard" href={card.url} target="_blank" rel="noreferrer">
        <span className="linkcard-icon"><Icon name="pin" /></span>
        <span className="grow"><b>{card.title}</b><small>{t('maps')}</small></span>
        <Icon name="external" size={18} />
      </a>
    )
  }
  if (card.type === 'approval') {
    const a = card.action
    return (
      <div className={`ticket ${a.status}`}>
        <div className="ticket-head"><span>{t('authRequired')}</span><span>{t('no')} {String(a.id).padStart(4, '0')}</span></div>
        <p className="ticket-body">{a.summary}</p>
        {a.status === 'pending' ? (
          <div className="ticket-actions">
            <button className="btn primary" onClick={() => onDecide(a.id, 'approve')}><Icon name="check" size={18} /> {t('confirm')}</button>
            <button className="btn ghost" onClick={() => onDecide(a.id, 'reject')}>{t('reject')}</button>
          </div>
        ) : (
          <div className="ticket-result">
            <span className={`stamp ${a.status}`}>{t(`st_${a.status}`) === `st_${a.status}` ? a.status : t(`st_${a.status}`)}</span>
            {a.result?.reason && <p className="ticket-note">{a.result.reason}</p>}
          </div>
        )}
      </div>
    )
  }
  return null
}

/* Minimal, safe text rendering: paragraphs, bullet lines, **bold**, links. */
const BULLET = /^\s*([-*•]|\d+\.)\s+/
const isRule = (l) => /^\s*([-*_]\s*){3,}$/.test(l)
const cellsOf = (row) => row.trim().replace(/^\|/, '').replace(/\|$/, '').split('|').map((c) => c.trim())
const isSeparator = (row) => cellsOf(row).every((c) => /^:?-{2,}:?$/.test(c))

let onWikiLink = null // set while a wiki page is rendered: [[Title]] opens that page

function inline(line) {
  return line.split(/(\[\[[^\[\]]+\]\]|`[^`]+`|\*\*[^*]+\*\*|\*[^*\s][^*]*\*|https?:\/\/\S+)/g).map((part, k) => {
    if (/^\[\[[^\[\]]+\]\]$/.test(part)) {
      const title = part.slice(2, -2).split('|')[0].trim()
      const label = part.slice(2, -2).split('|').pop().trim()
      const go = onWikiLink
      return go ? <button key={k} type="button" className="wiki-link" onClick={() => go(title)}>{label}</button> : <strong key={k}>{label}</strong>
    }
    if (/^`[^`]+`$/.test(part)) return <code key={k} className="inline-code">{part.slice(1, -1)}</code>
    if (/^\*\*[^*]+\*\*$/.test(part)) return <strong key={k}>{part.slice(2, -2)}</strong>
    if (/^\*[^*\s][^*]*\*$/.test(part)) return <em key={k}>{part.slice(1, -1)}</em>
    if (/^https?:\/\//.test(part)) return <a key={k} href={part} target="_blank" rel="noreferrer">{part.replace(/^https?:\/\/(www\.)?/, '').slice(0, 48)}</a>
    return part
  })
}

function mdTable(rows, key) {
  const data = rows.filter((r) => !isSeparator(r)).map(cellsOf)
  const hasHead = rows.length > 1 && isSeparator(rows[1])
  const [head, ...body] = hasHead ? data : [null, ...data]
  return (
    <div key={key} className="md-table-wrap">
      <table className="md-table">
        {head && <thead><tr>{head.map((c, i) => <th key={i}>{inline(c)}</th>)}</tr></thead>}
        <tbody>{body.map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{inline(c)}</td>)}</tr>)}</tbody>
      </table>
    </div>
  )
}

/* Small, safe Markdown: paragraphs, bullet lists, headings, tables, **bold**, *italic*, links, [[wiki links]]. */
export function renderText(text, onLink = null) {
  const before = onWikiLink
  onWikiLink = onLink
  try { return renderBlocks(text) } finally { onWikiLink = before }
}

function renderBlocks(text) {
  const out = []
  const lines = text.split('\n')
  let para = []
  const flush = () => {
    if (para.length) out.push(<p key={out.length}>{para.map((l, k) => <span key={k}>{k > 0 && <br />}{inline(l)}</span>)}</p>)
    para = []
  }
  for (let i = 0; i < lines.length;) {
    const line = lines[i]
    const fence = line.match(/^\s*```\s*([\w+#.-]*)/)
    if (fence) { // a code block (still open while the answer is being written)
      flush()
      const code = []
      i++
      while (i < lines.length && !/^\s*```\s*$/.test(lines[i])) code.push(lines[i++])
      i++
      out.push(<CodeBlock key={out.length} lang={fence[1]} code={code.join('\n')} />)
      continue
    }
    if (!line.trim() || isRule(line)) { flush(); i++; continue }
    if (/^\s*#{1,6}\s+/.test(line)) {
      flush()
      out.push(<h4 key={out.length} className="md-h">{inline(line.replace(/^\s*#{1,6}\s+/, ''))}</h4>)
      i++
      continue
    }
    if (/^\s*\|/.test(line)) {
      flush()
      const rows = []
      while (i < lines.length && /^\s*\|/.test(lines[i])) rows.push(lines[i++])
      out.push(mdTable(rows, out.length))
      continue
    }
    if (BULLET.test(line)) {
      flush()
      const items = []
      while (i < lines.length && BULLET.test(lines[i])) items.push(lines[i++].replace(BULLET, ''))
      out.push(<ul key={out.length}>{items.map((l, k) => <li key={k}>{inline(l)}</li>)}</ul>)
      continue
    }
    para.push(line)
    i++
  }
  flush()
  return out
}
