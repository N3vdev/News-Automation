import { useEffect, useState, useRef } from 'react'
import { useNavigate } from 'react-router-dom'
import { configApi } from '../api/configApi'
import { Square, ArrowDown, Trash2, Play, Loader } from 'lucide-react'
import RunProgress from '../components/RunProgress'

// ── localStorage helpers ────────────────────────────────────────────────────
function load(key, fallback) {
  try { const v = localStorage.getItem(key); return v !== null ? JSON.parse(v) : fallback }
  catch { return fallback }
}

// ── Log parsing ─────────────────────────────────────────────────────────────
const STRIP_PREFIX = /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \[\w+\s*\]\s*/
const DECOR        = /^[▓═╔╗╚╝║─█\s]+$/
const UI_SKIP      = /annotations\s*:|content\[:\d+\]|choice keys\s*:|FULL DUMP|model_dump/i

function parseEvents(raw) {
  if (!raw) return []
  const events = []

  for (const line of raw.split('\n')) {
    const text = line.replace(STRIP_PREFIX, '').trim()
    if (!text || DECOR.test(text) || UI_SKIP.test(text)) continue

    // Section headers → phase label
    const phaseMatch = text.match(/──\s*(.+?)\s*─+/)
    if (phaseMatch) {
      events.push({ kind: 'phase', text: phaseMatch[1].trim() }); continue
    }

    // Run banners
    if (text.startsWith('Topic   :') || text.startsWith('Topic  :'))
      { events.push({ kind: 'info', text: `Topic: ${text.split(':').slice(1).join(':').trim()}` }); continue }
    if (text.startsWith('Range   :') || text.startsWith('Range  :'))
      { events.push({ kind: 'info', text: `Date range: ${text.split(':').slice(1).join(':').trim()}` }); continue }
    if (text.includes('NEWS TRACKER') && text.includes('RUN STARTED'))
      { events.push({ kind: 'phase', text: 'Run started' }); continue }
    if (text.includes('RUN COMPLETE'))
      { events.push({ kind: 'success', text: 'Run complete' }); continue }

    // Skip raw run-header lines
    if (/^(Run ID|RUN ID|Model|AI provider|Web search|Output file)\s*:/.test(text)) continue

    // Progress / count summary: [PROGRESS]
    if (text.includes('[PROGRESS]')) {
      const clean = text.replace(/\[PROGRESS\]\s*/, '').replace(/Article\s+\d+\/\d+/, '').trim()
      if (clean) events.push({ kind: 'count', text: clean }); continue
    }

    // Token usage: [TOKENS]
    if (text.includes('[TOKENS]')) {
      const clean = text.replace(/\[TOKENS\]\s*/, '').trim()
      events.push({ kind: 'tokens', text: clean }); continue
    }

    if (text.match(/Generated \d+ quer/))
      { events.push({ kind: 'info', text }); continue }

    // Search query progress: [3/8] "query text"
    if (text.match(/\[\d+\/\d+\]\s+".+"/))
      { events.push({ kind: 'query', text: text.replace(/^\s*/, '') }); continue }

    if (text.match(/→ \d+ new URL/))
      { events.push({ kind: 'info', text: text.replace(/^\s*/, '') }); continue }

    if (text.match(/Unique URLs collected|After Excel URL filter|URLs collected|dedup|blocklist/i))
      { events.push({ kind: 'info', text: text.replace(/^\s*/, '') }); continue }

    // Article progress: [2/10] Title...
    if (text.match(/\[\d+\/\d+\]\s+[^"]/)) {
      const clean = text.replace(/^\s*/, '').replace(/^┌─\s*/, '')
      events.push({ kind: 'article', text: clean }); continue
    }

    // Article detail line
    if (text.match(/→\s+(openai|newspaper4k|playwright|trafilatura|requests|lxml)\s*\|/)) {
      const clean = text.replace(/^\s*│\s*/, '').replace(/→\s+/, '').trim()
      events.push({ kind: 'detail', text: clean }); continue
    }

    // GNews / GDELT collected URL
    if (text.match(/^↳\s+.+/))
      { events.push({ kind: 'url_item', text: text.replace(/^↳\s*/, '').trim() }); continue }

    // Column extraction: [Field] → value
    if (text.match(/^\[.+\]\s*→\s*.+/) && !text.match(/^\[\d+\/\d+\]/)) {
      const m = text.match(/^\[(.+?)\]\s*→\s*(.+)/)
      if (m) { events.push({ kind: 'field', text: `${m[1]}: ${m[2].trim()}` }); continue }
    }

    if (text.includes('[SKIP]')) {
      const reason = text.replace(/.*\[SKIP\]\s*/, '').trim()
      events.push({ kind: 'skip', text: `Skipped — ${reason}` }); continue
    }

    if (text.includes('[EXCEL]') && text.includes('✓'))
      { events.push({ kind: 'success', text: text.replace(/.*\[EXCEL\]\s*/, '').trim() }); continue }

    if (text.match(/^(Added to Excel|Scraped|Relevant|URLs found|Skipped|Errors)\s*:/))
      { events.push({ kind: 'stat', text: text.replace(/\s+/g, ' ') }); continue }

    if (text.includes('FATAL') || (text.includes('ERROR') && !text.includes('[EXCEL]'))) {
      const clean = text.replace(/.*?(FATAL|ERROR)\s*:?\s*/i, '').trim()
      events.push({ kind: 'error', text: clean || text }); continue
    }

    if (text.match(/Auto-desc|Generating extraction|All columns have/))
      { events.push({ kind: 'detail', text: text.replace(/^\s*/, '') }); continue }

    const stripped = text.replace(/[│┌└─\s]/g, '')
    if (stripped.length > 4)
      events.push({ kind: 'log', text: text.replace(/^[│┌└]\s*/, '').trim() })
  }

  return events
}

const KIND_STYLE = {
  phase:    { color: 'var(--accent-dark)',  prefix: '◆ ',   weight: 700, mono: false },
  success:  { color: '#15803d',             prefix: '✓ ',   weight: 600, mono: false },
  error:    { color: 'var(--danger-dark)',  prefix: '✕ ',   weight: 600, mono: false },
  skip:     { color: 'var(--text-subtle)',  prefix: '↷ ',   weight: 400, mono: true  },
  query:    { color: 'var(--text-muted)',   prefix: '',     weight: 400, mono: true  },
  article:  { color: 'var(--text)',         prefix: '▸ ',   weight: 600, mono: false },
  detail:   { color: 'var(--text-subtle)', prefix: '  ',   weight: 400, mono: true  },
  stat:     { color: '#15803d',             prefix: '  ',   weight: 700, mono: false },
  count:    { color: 'var(--accent)',       prefix: '# ',   weight: 700, mono: true  },
  info:     { color: 'var(--text-muted)',   prefix: '',     weight: 400, mono: false },
  log:      { color: 'var(--text-muted)',   prefix: '',     weight: 400, mono: true  },
  url_item: { color: '#0369a1',             prefix: '  ↳ ', weight: 400, mono: true  },
  field:    { color: 'var(--accent2)',      prefix: '    ', weight: 500, mono: true  },
  tokens:   { color: '#92400e',             prefix: '⬡ ',   weight: 500, mono: true  },
}

// ── Component ───────────────────────────────────────────────────────────────
export default function Status() {
  const navigate = useNavigate()
  const [logs,      setLogs]      = useState('')
  const [loading,   setLoading]   = useState(true)
  const [isRunning, setIsRunning] = useState(false)
  const [starting,  setStarting]  = useState(false)
  const [runError,  setRunError]  = useState(null)
  const [stopping,  setStopping]  = useState(false)

  const bottomRef   = useRef(null)
  const scrollRef   = useRef(null)
  const intervalRef = useRef(null)

  const isNearBottom = () => {
    const el = scrollRef.current
    if (!el) return true
    return el.scrollHeight - el.scrollTop - el.clientHeight < 120
  }

  const scrollToBottom = (force = false) => {
    if (force || isRunning || isNearBottom())
      bottomRef.current?.scrollIntoView({ behavior: 'smooth' })
  }

  const startPolling = () => {
    if (intervalRef.current) return
    intervalRef.current = setInterval(async () => {
      try {
        const [logRes, statusRes] = await Promise.all([
          configApi.getLogs(),
          configApi.getStatus().catch(() => null),
        ])
        setLogs(logRes?.logs || '')
        setIsRunning(statusRes?.running ?? false)
        scrollToBottom()
      } catch { setLogs('') }
    }, 2500)
  }

  const stopPolling = () => {
    clearInterval(intervalRef.current); intervalRef.current = null
  }

  const doFetch = async () => {
    try {
      const [logRes, statusRes] = await Promise.all([
        configApi.getLogs(),
        configApi.getStatus().catch(() => null),
      ])
      setLogs(logRes?.logs || '')
      setIsRunning(statusRes?.running ?? false)
      scrollToBottom()
    } catch { setLogs('') }
    setLoading(false)
  }

  useEffect(() => {
    doFetch()
    startPolling()
    return stopPolling
  }, [])

  // ── Run again (reads last form state from localStorage) ─────────────────
  const canRunAgain = !!(
    load('dash_topic', '') &&
    load('dash_columns', []).some(c => c.name?.trim()) &&
    load('dash_startDate', '')
  )

  const runAgain = async () => {
    const job = {
      topic:      load('dash_topic', '').trim(),
      columns:    load('dash_columns', []).filter(c => c.name?.trim()),
      start_date: load('dash_startDate', ''),
      end_date:   load('dash_endDate',   new Date().toISOString().split('T')[0]),
    }
    if (!job.topic || !job.columns.length || !job.start_date) {
      navigate('/')
      return
    }

    // Instant reset
    setLogs('')
    setIsRunning(false)
    setRunError(null)
    setStarting(true)
    stopPolling()

    try {
      await configApi.startRun(job)
      setIsRunning(true)
      startPolling()
    } catch (e) {
      setRunError(e.response?.data?.error || 'Failed to start. Check the New Run page.')
    }
    setStarting(false)
  }

  const stop = async () => {
    setStopping(true)
    try {
      await configApi.stopScraper().catch(() => {})
      doFetch()
    } finally { setStopping(false) }
  }

  const clearLogs = async () => {
    if (!confirm('Clear all logs?')) return
    await configApi.clearLogs()
    setLogs('')
  }

  const events = parseEvents(logs)

  return (
    <div style={{ height: 'calc(100vh - 56px)', display: 'flex', flexDirection: 'column' }}>

      {/* ── Header ─────────────────────────────────────────── */}
      <div className="page-header" style={{
        display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexShrink: 0,
      }}>
        <div>
          <div className="page-title">
            Status
            {isRunning && (
              <span style={{
                marginLeft: 10, fontSize: 11, fontFamily: 'var(--font-mono)',
                color: 'var(--accent2)', verticalAlign: 'middle',
                animation: 'blink 1.2s infinite',
              }}>● LIVE</span>
            )}
          </div>
          <div className="page-sub">
            {isRunning ? 'Scraper is running — updating live every 2.5s' : 'Last run summary'}
          </div>
        </div>

        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          {runError && (
            <span style={{ fontSize: 12, color: 'var(--danger-dark)' }}>⚠ {runError}</span>
          )}

          {isRunning ? (
            <button className="btn btn-danger" onClick={stop} disabled={stopping} style={{ fontSize: 12 }}>
              {stopping
                ? <><Loader size={13} style={{ animation: 'spin 1s linear infinite' }} /> Stopping…</>
                : <><Square size={12} /> Stop</>}
            </button>
          ) : (
            <button
              className="btn btn-primary"
              onClick={canRunAgain ? runAgain : () => navigate('/')}
              disabled={starting}
              style={{ fontSize: 12 }}
              title={canRunAgain ? 'Re-run with the same settings' : 'Go to New Run to configure a run'}
            >
              {starting
                ? <><Loader size={13} style={{ animation: 'spin 1s linear infinite' }} /> Starting…</>
                : <><Play size={12} fill="currentColor" /> {canRunAgain ? 'Run Again' : 'New Run'}</>}
            </button>
          )}

          <button className="btn btn-ghost" onClick={() => scrollToBottom(true)} style={{ fontSize: 12, padding: '7px 12px' }}>
            <ArrowDown size={12} />
          </button>
          <button className="btn btn-ghost" onClick={clearLogs} style={{ fontSize: 12, padding: '7px 12px' }}>
            <Trash2 size={12} />
          </button>
        </div>
      </div>

      {/* ── Progress bar ──────────────────────────────────── */}
      <div style={{ flexShrink: 0 }}>
        <RunProgress logs={logs} isRunning={isRunning} />
      </div>

      {/* ── Event feed ────────────────────────────────────── */}
      <div ref={scrollRef} style={{
        flex: 1, overflow: 'auto',
        background: 'var(--surface)',
        border: '1px solid var(--border)',
        borderRadius: 'var(--radius-lg)',
        padding: '14px 18px',
        display: 'flex', flexDirection: 'column', gap: 1,
      }}>
        {loading ? (
          <div style={{ color: 'var(--text-muted)', fontSize: 13 }}>Loading…</div>
        ) : events.length === 0 ? (
          <div style={{ color: 'var(--text-muted)', fontSize: 13 }}>
            No activity yet — start a run from the{' '}
            <span
              style={{ color: 'var(--accent)', cursor: 'pointer', textDecoration: 'underline' }}
              onClick={() => navigate('/')}
            >
              New Run
            </span>{' '}
            page.
          </div>
        ) : events.map((ev, i) => {
          const s       = KIND_STYLE[ev.kind] || KIND_STYLE.log
          const isPhase = ev.kind === 'phase'
          return (
            <div key={i} style={{
              fontSize: 12,
              fontFamily: s.mono ? 'var(--font-mono)' : 'inherit',
              color: s.color,
              fontWeight: s.weight,
              marginTop: isPhase ? 10 : 0,
              paddingLeft: isPhase ? 0 : 2,
              lineHeight: isPhase ? 2 : 1.65,
              letterSpacing: isPhase ? '0.02em' : 0,
              borderTop: isPhase ? '1px solid var(--border)' : 'none',
              paddingTop: isPhase ? 8 : 0,
            }}>
              {s.prefix}{ev.text}
            </div>
          )
        })}
        <div ref={bottomRef} />
      </div>

      <style>{`
        @keyframes spin  { from{transform:rotate(0deg)} to{transform:rotate(360deg)} }
        @keyframes blink { 0%,100%{opacity:1} 50%{opacity:.3} }
      `}</style>
    </div>
  )
}
