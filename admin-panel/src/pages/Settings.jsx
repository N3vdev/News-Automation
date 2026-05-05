import { useEffect, useState, useRef } from 'react'
import { Eye, EyeOff, KeyRound, CheckCircle, Cloud } from 'lucide-react'
import { configApi } from '../api/configApi'

function Field({ label, hint, children }) {
  return (
    <div>
      <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--text)', marginBottom: hint ? 2 : 6 }}>{label}</div>
      {hint && <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 6 }}>{hint}</div>}
      {children}
    </div>
  )
}

function PasswordInput({ value, onChange, placeholder }) {
  const [show, setShow] = useState(false)
  return (
    <div style={{ position: 'relative' }}>
      <input
        type={show ? 'text' : 'password'}
        value={value} onChange={onChange}
        placeholder={placeholder}
        style={{ paddingRight: 40 }}
        autoComplete="new-password"
      />
      <button
        type="button"
        onClick={() => setShow(v => !v)}
        style={{ position: 'absolute', right: 10, top: '50%', transform: 'translateY(-50%)', background: 'none', color: 'var(--text-muted)', padding: 4 }}
        title={show ? 'Hide' : 'Show'}
      >
        {show ? <EyeOff size={14} /> : <Eye size={14} />}
      </button>
    </div>
  )
}

// ── Animated pill toggle ──────────────────────────────────────────────────────
function SourceToggle({ cfgKey, label, sub, color, value, onChange }) {
  const on = value
  return (
    <div
      onClick={() => onChange(!on)}
      style={{
        display: 'flex', alignItems: 'center', justifyContent: 'space-between',
        padding: '13px 16px',
        background: on ? `${color}0e` : 'var(--surface2)',
        border: `1.5px solid ${on ? `${color}45` : 'var(--border)'}`,
        borderRadius: 'var(--radius)',
        cursor: 'pointer',
        transition: 'background 0.15s ease, border-color 0.15s ease',
        userSelect: 'none',
      }}
    >
      <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
        <div style={{
          width: 8, height: 8, borderRadius: '50%', flexShrink: 0,
          background: on ? color : 'var(--border-strong)',
          boxShadow: on ? `0 0 7px ${color}` : 'none',
          transition: 'background 0.15s, box-shadow 0.15s',
        }} />
        <div>
          <div style={{ fontSize: 13, fontWeight: 600, color: on ? color : 'var(--text)', transition: 'color 0.15s' }}>{label}</div>
          <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 1 }}>{sub}</div>
        </div>
      </div>
      {/* Pill toggle */}
      <div style={{
        width: 40, height: 22, borderRadius: 99, flexShrink: 0,
        background: on ? color : 'var(--border-strong)',
        position: 'relative', transition: 'background 0.15s ease',
      }}>
        <div style={{
          position: 'absolute', top: 3,
          left: on ? 21 : 3,
          width: 16, height: 16, borderRadius: '50%',
          background: '#fff',
          boxShadow: '0 1px 4px rgba(0,0,0,0.25)',
          transition: 'left 0.15s ease',
        }} />
      </div>
    </div>
  )
}

// ── Auto-save status indicator ────────────────────────────────────────────────
function SaveStatus({ status }) {
  if (!status) return null
  const isError = status === 'error'
  return (
    <div style={{
      display: 'flex', alignItems: 'center', gap: 6,
      fontSize: 12, fontWeight: 500,
      color: isError ? 'var(--danger-dark)' : 'var(--success-dark)',
      animation: 'fadeIn 0.2s ease',
      transition: 'opacity 0.3s',
    }}>
      {isError
        ? <span style={{ color: 'var(--danger)' }}>⚠ Save failed</span>
        : <><Cloud size={13} /> Saved</>}
    </div>
  )
}

export default function Settings() {
  const [cfg, setCfg]               = useState(null)
  const [creds, setCreds]           = useState({ openai_api_key: '' })
  const [credStatus, setCredStatus] = useState(null)
  const [saveStatus, setSaveStatus] = useState(null)   // null | 'saving' | 'saved' | 'error'
  const [savingCreds, setSavingCreds] = useState(false)
  const [savedCreds, setSavedCreds]   = useState(false)
  const [loadError, setLoadError]   = useState(null)
  const [credError, setCredError]   = useState(null)
  const isFirstLoad = useRef(true)
  const saveTimer   = useRef(null)
  const saveStatusTimer = useRef(null)

  // ── Load on mount ──────────────────────────────────────────────────────────
  useEffect(() => {
    configApi.getConfig()
      .then(data => { setCfg(data); isFirstLoad.current = true })
      .catch(() => setLoadError('Cannot connect to server. Is the backend running?'))
    configApi.getCredentials().then(setCredStatus).catch(() => {})
  }, [])

  // ── Auto-save on any cfg change (debounced 500ms) ─────────────────────────
  useEffect(() => {
    if (!cfg) return
    // Skip the very first state set from the load
    if (isFirstLoad.current) { isFirstLoad.current = false; return }

    clearTimeout(saveTimer.current)
    clearTimeout(saveStatusTimer.current)
    setSaveStatus('saving')

    saveTimer.current = setTimeout(async () => {
      try {
        await configApi.saveConfig(cfg)
        setSaveStatus('saved')
        saveStatusTimer.current = setTimeout(() => setSaveStatus(null), 2200)
      } catch {
        setSaveStatus('error')
        saveStatusTimer.current = setTimeout(() => setSaveStatus(null), 3500)
      }
    }, 500)

    return () => {
      clearTimeout(saveTimer.current)
      clearTimeout(saveStatusTimer.current)
    }
  }, [cfg])

  const set = (key, val) => setCfg(c => ({ ...c, [key]: val }))

  // ── Credentials save ──────────────────────────────────────────────────────
  const saveCreds = async () => {
    if (!creds.openai_api_key) return
    setSavingCreds(true); setCredError(null)
    try {
      await configApi.saveCredentials(creds)
      const updated = await configApi.getCredentials()
      setCredStatus(updated)
      setCreds({ openai_api_key: '' })
      setSavedCreds(true)
      setTimeout(() => setSavedCreds(false), 2000)
    } catch { setCredError('Failed to save credentials.') }
    setSavingCreds(false)
  }

  // ── Error / loading states ────────────────────────────────────────────────
  if (loadError && !cfg) return (
    <div>
      <div className="page-header"><div className="page-title">Settings</div></div>
      <div className="card" style={{ color: 'var(--danger)', fontSize: 13 }}>⚠ {loadError}</div>
    </div>
  )

  if (!cfg) return <div style={{ color: 'var(--text-muted)', padding: 40 }}>Loading...</div>

  const allSourcesOff = !cfg.use_openai_search && !cfg.use_gnews && !cfg.use_gdelt

  return (
    <div style={{ animation: 'fadeInUp 0.25s ease' }}>

      {/* ── Header ─────────────────────────────────────────────────────── */}
      <div className="page-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
        <div>
          <div className="page-title">Settings</div>
          <div className="page-sub">Changes save automatically</div>
        </div>
        <div style={{ minWidth: 80, display: 'flex', justifyContent: 'flex-end', paddingTop: 4 }}>
          {saveStatus === 'saving'
            ? <div style={{ fontSize: 12, color: 'var(--text-subtle)', display: 'flex', alignItems: 'center', gap: 5 }}>
                <div style={{ width: 10, height: 10, borderRadius: '50%', border: '2px solid var(--accent)', borderTopColor: 'transparent', animation: 'spin 0.7s linear infinite' }} />
                Saving…
              </div>
            : <SaveStatus status={saveStatus === 'saved' ? 'saved' : saveStatus === 'error' ? 'error' : null} />
          }
        </div>
      </div>

      {/* ── API Keys ────────────────────────────────────────────────────── */}
      <div className="card">
        <div className="card-title" style={{ display: 'flex', alignItems: 'center', gap: 6 }}>
          <KeyRound size={12} /> API Keys
        </div>
        <div style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 14 }}>
          Keys are stored in <code style={{ fontFamily: 'var(--font-mono)', background: 'var(--surface2)', padding: '1px 5px', borderRadius: 4 }}>.env</code> — never sent to the browser. Leave blank to keep existing.
        </div>

        {credStatus && (
          <div style={{ display: 'flex', gap: 12, marginBottom: 14 }}>
            {[
              { label: 'OpenAI', set: credStatus.openai_key_set, hint: credStatus.openai_key_hint },
              { label: 'AI Provider', set: credStatus.ai_key_set, hint: credStatus.ai_key_hint },
            ].map(({ label, set: isSet, hint }) => (
              <div key={label} style={{
                flex: 1, display: 'flex', alignItems: 'center', gap: 8,
                padding: '8px 12px', borderRadius: 'var(--radius)',
                background: isSet ? 'var(--success-light)' : 'var(--surface2)',
                border: `1px solid ${isSet ? '#bbf7d0' : 'var(--border)'}`,
              }}>
                {isSet
                  ? <CheckCircle size={13} style={{ color: 'var(--success)', flexShrink: 0 }} />
                  : <KeyRound   size={13} style={{ color: 'var(--text-muted)', flexShrink: 0 }} />}
                <div>
                  <div style={{ fontSize: 11, fontWeight: 600, color: isSet ? 'var(--success)' : 'var(--text-muted)' }}>
                    {label} — {isSet ? 'configured' : 'not set'}
                  </div>
                  {hint && <div style={{ fontSize: 10, fontFamily: 'var(--font-mono)', color: 'var(--text-muted)', marginTop: 1 }}>{hint}</div>}
                </div>
              </div>
            ))}
          </div>
        )}

        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
          <Field label="OpenAI API Key" hint="Used for web search (gpt-4o-mini-search-preview)">
            <PasswordInput
              value={creds.openai_api_key}
              onChange={e => setCreds(c => ({ ...c, openai_api_key: e.target.value }))}
              placeholder={credStatus?.openai_key_set ? 'Leave blank to keep existing' : 'sk-...'}
            />
          </Field>
        </div>

        {credError && <div style={{ color: 'var(--danger)', fontSize: 12, marginTop: 10 }}>⚠ {credError}</div>}

        <div style={{ marginTop: 14, display: 'flex', justifyContent: 'flex-end' }}>
          <button
            className="btn btn-primary"
            onClick={saveCreds}
            disabled={savingCreds || !creds.openai_api_key}
            style={{ fontSize: 12 }}
          >
            <KeyRound size={13} />
            {savingCreds ? 'Saving…' : savedCreds ? '✓ Saved' : 'Save Keys'}
          </button>
        </div>
      </div>

      {/* ── Search Sources ──────────────────────────────────────────────── */}
      <div className="card">
        <div className="card-title">Search Sources</div>
        <div style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 18 }}>
          Toggle which sources collect article URLs. OpenAI has a dev-mode cap; GNews and GDELT are uncapped.
        </div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
          <SourceToggle cfgKey="use_openai_search" label="OpenAI Web Search"  sub="gpt-4o-mini-search-preview · dev URL cap applies"  color="#6366f1" value={cfg.use_openai_search ?? true}  onChange={v => set('use_openai_search', v)} />
          <SourceToggle cfgKey="use_gnews"         label="Google News (GNews)" sub="Free · no API key · pip install gnews required"     color="#10b981" value={cfg.use_gnews  ?? false} onChange={v => set('use_gnews',  v)} />
          <SourceToggle cfgKey="use_gdelt"         label="GDELT"               sub="Free news index · broader coverage · slower"        color="#f59e0b" value={cfg.use_gdelt ?? false} onChange={v => set('use_gdelt', v)} />
        </div>
        {allSourcesOff && (
          <div style={{
            marginTop: 14, padding: '10px 14px',
            background: 'var(--danger-light)', border: '1.5px solid #fecaca',
            borderRadius: 'var(--radius)', fontSize: 12, color: 'var(--danger-dark)',
            display: 'flex', alignItems: 'center', gap: 8,
          }}>
            <span>⚠</span> At least one source must be enabled or the scraper will abort.
          </div>
        )}
      </div>

      {/* ── Domain Lists ────────────────────────────────────────────────── */}
      <div className="card">
        <div className="card-title">Domain Lists</div>
        {(() => {
          const bl = cfg.domain_blocklist  || []
          const sl = cfg.domain_sourcelist || []
          const conflicts = sl.filter(d => bl.includes(d))
          return conflicts.length ? (
            <div style={{ marginBottom: 14, padding: '9px 13px', background: '#fef3c7', border: '1.5px solid #fcd34d', borderRadius: 'var(--radius)', fontSize: 12, color: '#92400e' }}>
              ⚠ Conflict: <strong>{conflicts.join(', ')}</strong> — blocklist takes priority.
            </div>
          ) : null
        })()}
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
          <Field label="Domain Blocklist" hint="Never fetch from these domains (one per line)">
            <textarea
              rows={7}
              value={(cfg.domain_blocklist || []).join('\n')}
              onChange={e => set('domain_blocklist', e.target.value.split('\n').map(s => s.trim()).filter(Boolean))}
              placeholder={'newjerseytelegraph.com\ncaliforniatelegraph.com\n...'}
              style={{ fontFamily: 'var(--font-mono)', fontSize: 11, resize: 'vertical' }}
            />
          </Field>
          <Field label="Trusted Source List" hint="Always search these domains via GNews (one per line)">
            <textarea
              rows={7}
              value={(cfg.domain_sourcelist || []).join('\n')}
              onChange={e => set('domain_sourcelist', e.target.value.split('\n').map(s => s.trim()).filter(Boolean))}
              placeholder={'rechargenews.com\nhydrogeninsight.com\nh2-view.com'}
              style={{ fontFamily: 'var(--font-mono)', fontSize: 11, resize: 'vertical' }}
            />
          </Field>
        </div>
      </div>

      {/* ── AI Model ────────────────────────────────────────────────────── */}
      <div className="card">
        <div className="card-title">AI Model</div>
        <div style={{ fontSize: 12, color: 'var(--text-muted)', marginBottom: 14 }}>
          Used for query generation, relevance filtering, date extraction, and column extraction.
        </div>
        <Field label="Model" hint="e.g. gpt-4o-mini, gpt-4o">
          <input value={cfg.ai_model || ''} onChange={e => set('ai_model', e.target.value)} placeholder="gpt-4o-mini" />
        </Field>
        <div style={{ marginTop: 10, fontSize: 11, color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
          ℹ Web search always uses gpt-4o-mini-search-preview regardless of this setting.
        </div>
      </div>

      {/* ── Scraper Settings ─────────────────────────────────────────────── */}
      <div className="card">
        <div className="card-title">Scraper Settings</div>
        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 16 }}>
          <Field label="Request Delay (s)" hint="Between article fetches">
            <input type="number" min={0} max={30}
              value={cfg.request_delay_seconds ?? 2}
              onChange={e => set('request_delay_seconds', +e.target.value)} />
          </Field>
          <Field label="Max Article Text (chars)" hint="Truncate before sending to AI">
            <input type="number"
              value={cfg.max_article_text_chars ?? 8000}
              onChange={e => set('max_article_text_chars', +e.target.value)} />
          </Field>
          <Field label="Min Article Text (chars)" hint="Skip articles shorter than this">
            <input type="number"
              value={cfg.min_article_text_chars ?? 300}
              onChange={e => set('min_article_text_chars', +e.target.value)} />
          </Field>
          <Field label="Fuzzy Dedup Threshold (%)" hint="85 = recommended">
            <input type="number" min={50} max={100}
              value={cfg.duplicate_detection?.fuzzy_match_threshold ?? 85}
              onChange={e => setCfg(c => ({ ...c, duplicate_detection: { ...c.duplicate_detection, fuzzy_match_threshold: +e.target.value } }))} />
          </Field>
        </div>
      </div>

      {/* ── File Paths ──────────────────────────────────────────────────── */}
      <div className="card">
        <div className="card-title">File Paths</div>
        <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
          <Field label="Log File">
            <input value={cfg.log_file || ''} onChange={e => set('log_file', e.target.value)} placeholder="run_log.txt" />
          </Field>
          <Field label="Raw Articles File">
            <input value={cfg.raw_article_file || ''} onChange={e => set('raw_article_file', e.target.value)} placeholder="raw_articles.txt" />
          </Field>
        </div>
      </div>

      <style>{`
        @keyframes spin    { from { transform: rotate(0deg) } to { transform: rotate(360deg) } }
        @keyframes fadeIn  { from { opacity: 0 } to { opacity: 1 } }
        @keyframes fadeInUp{ from { opacity: 0; transform: translateY(10px) } to { opacity: 1; transform: translateY(0) } }
      `}</style>
    </div>
  )
}
