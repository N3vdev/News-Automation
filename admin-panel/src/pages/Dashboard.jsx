import { useState, useEffect, useRef } from 'react'
import { useNavigate } from 'react-router-dom'
import { Plus, Trash2, Play, Square, Loader, ArrowRight, Clock } from 'lucide-react'
import { configApi } from '../api/configApi'
import RunProgress from '../components/RunProgress'
import '../App.css'

const DEFAULT_COLUMNS = [
  { name: '', description: '' },
  { name: '', description: '' },
  { name: '', description: '' },
]

function daysAgo(n) {
  const d = new Date()
  d.setDate(d.getDate() - n)
  return d.toISOString().split('T')[0]
}

function load(key, fallback) {
  try { const v = localStorage.getItem(key); return v !== null ? JSON.parse(v) : fallback }
  catch { return fallback }
}
function save(key, value) {
  try { localStorage.setItem(key, JSON.stringify(value)) } catch {}
}

export default function Dashboard() {
  const navigate = useNavigate()

  const [topic,     setTopic]     = useState(() => load('dash_topic',     ''))
  const [columns,   setColumns]   = useState(() => load('dash_columns',   DEFAULT_COLUMNS))
  const [startDate, setStartDate] = useState(() => load('dash_startDate', daysAgo(7)))
  const [endDate,   setEndDate]   = useState(() => load('dash_endDate',   new Date().toISOString().split('T')[0]))
  const [running,   setRunning]   = useState(false)
  const [status,    setStatus]    = useState(null)
  const [logs,      setLogs]      = useState('')
  const [error,     setError]     = useState(null)
  const [stopping,  setStopping]  = useState(false)
  const [tick,      setTick]      = useState(0)

  const pollRef = useRef(null)
  const tickRef = useRef(null)

  useEffect(() => { save('dash_topic',     topic)     }, [topic])
  useEffect(() => { save('dash_columns',   columns)   }, [columns])
  useEffect(() => { save('dash_startDate', startDate) }, [startDate])
  useEffect(() => { save('dash_endDate',   endDate)   }, [endDate])

  const today    = new Date().toISOString().split('T')[0]
  const dayCount = (startDate && endDate) ? Math.round((new Date(endDate) - new Date(startDate)) / 86400000) : 0

  const startPolling = () => {
    if (pollRef.current) return
    pollRef.current = setInterval(async () => {
      try {
        const [s, logRes] = await Promise.all([
          configApi.getStatus(),
          configApi.getLogs().catch(() => ({ logs: '' })),
        ])
        setStatus(s)
        setRunning(s.running)
        setLogs(logRes?.logs || '')
        if (!s.running) stopPolling()
      } catch {}
    }, 3000)
    tickRef.current = setInterval(() => setTick(t => t + 1), 1000)
  }

  const stopPolling = () => {
    clearInterval(pollRef.current); pollRef.current = null
    clearInterval(tickRef.current); tickRef.current = null
  }

  useEffect(() => {
    configApi.getStatus()
      .then(s => {
        setStatus(s)
        if (s?.running) {
          setRunning(true)
          startPolling()
          // Also fetch initial logs
          configApi.getLogs().then(r => setLogs(r?.logs || '')).catch(() => {})
        }
      })
      .catch(() => {})
    return stopPolling
  }, [])

  const clearForm = () => {
    setTopic(''); setColumns(DEFAULT_COLUMNS); setStartDate(daysAgo(7))
    setEndDate(new Date().toISOString().split('T')[0]); setError(null)
    ;['dash_topic', 'dash_columns', 'dash_startDate', 'dash_endDate'].forEach(k => localStorage.removeItem(k))
  }

  const addColumn    = () => setColumns(c => [...c, { name: '', description: '' }])
  const removeColumn = i  => setColumns(c => c.filter((_, j) => j !== i))
  const updateColumn = (i, field, value) =>
    setColumns(c => c.map((col, j) => j === i ? { ...col, [field]: value } : col))

  const run = async () => {
    setError(null)
    if (!topic.trim())                           return setError('Please enter a topic prompt.')
    const validCols = columns.filter(c => c.name.trim())
    if (!validCols.length)                       return setError('Please add at least one column.')
    if (!startDate)                              return setError('Please select a start date.')
    if (!endDate)                                return setError('Please select an end date.')
    if (endDate < startDate)                     return setError('End date must be after start date.')

    // ── Instant reset — clear before the API call ──────────────────────
    setLogs('')
    setStatus(null)
    setRunning(false)
    stopPolling()

    try {
      const result = await configApi.startRun({ topic: topic.trim(), columns: validCols, start_date: startDate, end_date: endDate })
      setStatus(result.status)
      setRunning(true)
      startPolling()
    } catch (e) {
      setError(e.response?.data?.error || 'Failed to start scraper. Is the backend running?')
    }
  }

  const stop = async () => {
    setStopping(true)
    try {
      await configApi.stopScraper()
      const s = await configApi.getStatus()
      setStatus(s); setRunning(false); stopPolling()
    } catch (e) { setError(e.response?.data?.error || 'Failed to stop.') }
    setStopping(false)
  }

  const elapsed    = status?.startedAt ? Math.round((Date.now() - new Date(status.startedAt)) / 1000) : 0
  void tick
  const elapsedStr = elapsed >= 60 ? `${Math.floor(elapsed / 60)}m ${elapsed % 60}s` : `${elapsed}s`
  const validColCount = columns.filter(c => c.name.trim()).length

  return (
    <div style={{ animation: 'fadeInUp 0.25s ease' }}>

      {/* ── Header ───────────────────────────────────────── */}
      <div className="page-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
        <div>
          <div className="page-title">New Scraper Run</div>
          <div className="page-sub">Define your topic, columns and date range — AI handles the rest</div>
        </div>
        <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
          <button className="btn btn-ghost" style={{ fontSize: 12 }} onClick={clearForm}>
            Clear
          </button>
          {running ? (
            <button className="btn btn-danger" onClick={stop} disabled={stopping}>
              {stopping
                ? <><Loader size={14} style={{ animation: 'spin 1s linear infinite' }} /> Stopping…</>
                : <><Square size={13} /> Stop</>}
            </button>
          ) : (
            <button className="btn btn-primary" onClick={run}>
              <Play size={13} fill="currentColor" /> Run Scraper
            </button>
          )}
        </div>
      </div>

      {/* ── Running banner ────────────────────────────────── */}
      {running && (
        <div className="status-banner status-banner-running">
          <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
            <Loader size={14} style={{ animation: 'spin 1s linear infinite', color: 'var(--accent)' }} />
            <span style={{ fontSize: 13, fontWeight: 600, color: 'var(--accent)' }}>Scraper running</span>
            {status?.startedAt && (
              <span style={{ display: 'flex', alignItems: 'center', gap: 4, fontSize: 12, color: 'var(--text-muted)' }}>
                <Clock size={11} /> {elapsedStr}
              </span>
            )}
          </div>
          <button
            className="btn btn-ghost"
            style={{ fontSize: 12, padding: '5px 12px' }}
            onClick={() => navigate('/logs')}
          >
            Full log <ArrowRight size={12} />
          </button>
        </div>
      )}

      {/* ── Finished banner ───────────────────────────────── */}
      {!running && status?.finishedAt && (
        <div className={`status-banner ${status.exitCode === 0 ? 'status-banner-success' : 'status-banner-error'}`}>
          <span style={{ fontSize: 13, fontWeight: 500, color: status.exitCode === 0 ? 'var(--success-dark)' : 'var(--danger-dark)' }}>
            {status.exitCode === 0
              ? '✓ Last run finished successfully'
              : `⚠ ${status.error || 'Run failed — check Status for details'}`}
          </span>
          <span style={{ color: 'var(--text-subtle)', fontFamily: 'var(--font-mono)', fontSize: 11 }}>
            {new Date(status.finishedAt).toLocaleTimeString()}
          </span>
        </div>
      )}

      {/* ── Progress bar (visible while running or just finished) ─────── */}
      <RunProgress logs={logs} isRunning={running} />

      {/* ── Topic ─────────────────────────────────────────── */}
      <div className="card">
        <div className="card-title">Topic Prompt</div>
        <textarea
          rows={3}
          placeholder="e.g. global green hydrogen project announcements and investments by companies"
          value={topic}
          onChange={e => setTopic(e.target.value)}
          style={{ fontSize: 13.5, lineHeight: 1.75 }}
        />
        <div style={{ fontSize: 11, color: 'var(--text-muted)', marginTop: 8, lineHeight: 1.5 }}>
          AI will generate targeted search queries and determine article relevance from this prompt.
        </div>
      </div>

      {/* ── Columns + Date Range ──────────────────────────── */}
      <div style={{ display: 'grid', gridTemplateColumns: '1fr 256px', gap: 14, alignItems: 'start' }}>

        {/* Column Builder */}
        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-title" style={{ display: 'flex', alignItems: 'center', justifyContent: 'space-between' }}>
            <span>Columns</span>
            <span style={{
              background: 'var(--accent-light)', color: 'var(--accent-dark)',
              borderRadius: 99, padding: '2px 8px', fontSize: 10, fontWeight: 700,
              letterSpacing: '0.04em',
            }}>
              {validColCount} defined
            </span>
          </div>

          {/* Header row */}
          <div style={{ display: 'grid', gridTemplateColumns: '26px 1fr 1fr 34px', gap: 10, marginBottom: 4, padding: '0 6px' }}>
            <div />
            {['Column Name', 'Description (optional)'].map(h => (
              <div key={h} style={{ fontSize: 10, fontWeight: 600, color: 'var(--text-subtle)', textTransform: 'uppercase', letterSpacing: '0.08em' }}>{h}</div>
            ))}
            <div />
          </div>

          <div style={{ display: 'flex', flexDirection: 'column', gap: 3 }}>
            {columns.map((col, i) => (
              <div key={i} className="col-row" style={{ animationDelay: `${i * 0.03}s` }}>
                <span className="col-num">{i + 1}</span>
                <input
                  placeholder="e.g. Project Name"
                  value={col.name}
                  onChange={e => updateColumn(i, 'name', e.target.value)}
                />
                <input
                  placeholder="e.g. Official name of the project"
                  value={col.description}
                  onChange={e => updateColumn(i, 'description', e.target.value)}
                />
                <button
                  className="btn btn-danger btn-icon"
                  onClick={() => removeColumn(i)}
                  title="Remove column"
                >
                  <Trash2 size={13} />
                </button>
              </div>
            ))}
          </div>

          <button className="btn btn-ghost" style={{ marginTop: 10, fontSize: 12 }} onClick={addColumn}>
            <Plus size={13} /> Add Column
          </button>
        </div>

        {/* Date Range */}
        <div className="card" style={{ marginBottom: 0 }}>
          <div className="card-title">Date Range</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>

            <div>
              <div style={{ fontSize: 11, fontWeight: 600, color: 'var(--text-muted)', marginBottom: 5 }}>From</div>
              <input type="date" value={startDate} max={today} onChange={e => setStartDate(e.target.value)} />
            </div>

            <div>
              <div style={{ fontSize: 11, fontWeight: 600, color: 'var(--text-muted)', marginBottom: 5 }}>To</div>
              <input type="date" value={endDate} min={startDate || undefined} max={today} onChange={e => setEndDate(e.target.value)} />
            </div>

            {startDate && (
              <div style={{
                background: 'linear-gradient(135deg, rgba(99,102,241,0.05), rgba(139,92,246,0.03))',
                border: '1.5px solid rgba(99,102,241,0.15)',
                borderRadius: 'var(--radius)', padding: '10px 13px',
              }}>
                <div style={{ fontSize: 10, color: 'var(--text-subtle)', textTransform: 'uppercase', letterSpacing: '0.07em', marginBottom: 2 }}>Window</div>
                <div style={{ fontSize: 17, fontWeight: 700, color: 'var(--accent)', fontFamily: 'var(--font-mono)' }}>
                  {dayCount} <span style={{ fontSize: 11, fontWeight: 500, color: 'var(--text-muted)' }}>day{dayCount !== 1 ? 's' : ''}</span>
                </div>
              </div>
            )}
          </div>
        </div>

      </div>

      {/* ── Error ─────────────────────────────────────────── */}
      {error && (
        <div style={{
          marginTop: 14, padding: '10px 15px',
          background: 'var(--danger-light)',
          border: '1.5px solid #fecaca',
          borderRadius: 'var(--radius)',
          fontSize: 13, color: 'var(--danger-dark)',
          animation: 'fadeIn 0.15s ease',
          display: 'flex', alignItems: 'center', gap: 8,
        }}>
          <span>⚠</span> {error}
        </div>
      )}

      <style>{`
        @keyframes spin    { from { transform: rotate(0deg) } to { transform: rotate(360deg) } }
        @keyframes fadeIn  { from { opacity: 0 } to { opacity: 1 } }
        @keyframes fadeInUp{ from { opacity: 0; transform: translateY(10px) } to { opacity: 1; transform: translateY(0) } }
      `}</style>
    </div>
  )
}
