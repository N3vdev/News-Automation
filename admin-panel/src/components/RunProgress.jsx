import { useState, useEffect } from 'react'
import { configApi } from '../api/configApi'

// ── Phase definitions (linear — Running covers all chunk work) ──────────────
const PHASES = [
  { id: 'setup',   label: 'Setup',   signals: ['Pre-step', 'Column Description', 'enrichment'] },
  { id: 'queries', label: 'Queries', signals: ['Phase 0', 'Generating Search Queries'] },
  { id: 'running', label: 'Running', signals: [
    'Chunk', 'Phase 1A', 'Phase 1B+C', 'Phase 1D',
    'OpenAI Web Search', 'GNews Search', 'GDELT Search',
    'Pre-filter: Date', 'Batch', 'Processing Articles',
    '[PROGRESS] Collected', '[PROGRESS] Article',
  ]},
  { id: 'done', label: 'Done', signals: ['RUN COMPLETE'] },
]

// ── Source definitions ──────────────────────────────────────────────────────
const SOURCES = [
  {
    id: 'openai', label: 'OpenAI', color: '#6366f1', cfgKey: 'use_openai_search',
    startSig: ['Phase 1A:', 'OpenAI Web Search'],
    doneSig:  ['Phase 1A complete'],
    errorSig: ['[ERROR] Phase 1A'],
  },
  {
    id: 'gnews', label: 'GNews', color: '#10b981', cfgKey: 'use_gnews',
    startSig: ['Phase 1B+C:', 'GNews Search'],
    doneSig:  ['Phase 1B+C complete', 'GNews URLs collected'],
    errorSig: ['[ERROR] Phase 1B'],
  },
  {
    id: 'gdelt', label: 'GDELT', color: '#f59e0b', cfgKey: 'use_gdelt',
    startSig: ['Phase 1D:', 'GDELT Search'],
    doneSig:  ['Phase 1D complete', 'GDELT URLs collected'],
    errorSig: ['[ERROR] Phase 1D'],
  },
]

// ── Parsers ─────────────────────────────────────────────────────────────────

function detectPhaseIdx(logs) {
  if (!logs) return -1
  let current = -1
  for (const line of logs.split('\n')) {
    for (let i = 0; i < PHASES.length; i++) {
      if (PHASES[i].signals.some(sig => line.includes(sig))) current = i
    }
  }
  return current
}

function detectSources(logs) {
  if (!logs) return { openai: 'idle', gnews: 'idle', gdelt: 'idle' }
  const state = { openai: 'idle', gnews: 'idle', gdelt: 'idle' }
  for (const line of logs.split('\n')) {
    // Each new chunk resets source state so badges reflect the current chunk
    if (/── Chunk \d+\/\d+:/.test(line)) {
      state.openai = 'idle'; state.gnews = 'idle'; state.gdelt = 'idle'
      continue
    }
    if (line.includes('[PROGRESS] Collected')) {
      for (const src of SOURCES) {
        if (state[src.id] === 'active') state[src.id] = 'done'
      }
      continue
    }
    for (const src of SOURCES) {
      if (src.startSig.some(s => line.includes(s)) && state[src.id] === 'idle') state[src.id] = 'active'
      if (src.errorSig.some(s => line.includes(s))) { state[src.id] = 'error'; continue }
      if (src.doneSig.some(s => line.includes(s))) state[src.id] = 'done'
    }
  }
  return state
}

function detectChunk(logs) {
  if (!logs) return null
  let last = null
  for (const line of logs.split('\n')) {
    const m = line.match(/── Chunk (\d+)\/(\d+):\s*(\S+)\s*→\s*(\S+)/)
    if (m) last = { n: parseInt(m[1]), total: parseInt(m[2]), start: m[3], end: m[4] }
  }
  return last
}

function detectBatch(logs) {
  if (!logs) return null
  let last = null
  for (const line of logs.split('\n')) {
    const m = line.match(/── Batch (\d+)\/(\d+)/)
    if (m) last = { n: parseInt(m[1]), total: parseInt(m[2]) }
  }
  return last
}

function detectArticleProgress(logs) {
  if (!logs) return null
  let last = null
  for (const line of logs.split('\n')) {
    const m = line.match(/\[PROGRESS\]\s+Article\s+(\d+)\/(\d+)/i)
    if (m) last = { n: parseInt(m[1]), total: parseInt(m[2]) }
  }
  return last
}

// ── Shared thin progress bar ────────────────────────────────────────────────
function Bar({ value, total, color = 'linear-gradient(90deg, var(--accent), var(--accent2))' }) {
  const pct = total > 0 ? Math.min(100, (value / total) * 100) : 0
  return (
    <div style={{ height: 5, borderRadius: 99, background: 'var(--surface3)', overflow: 'hidden' }}>
      <div style={{
        height: '100%', borderRadius: 99, background: color,
        width: `${pct}%`, transition: 'width 0.6s ease',
      }} />
    </div>
  )
}

// ── Component ───────────────────────────────────────────────────────────────
export default function RunProgress({ logs, isRunning }) {
  const [cfg, setCfg] = useState(null)

  useEffect(() => {
    configApi.getConfig().then(c => setCfg(c)).catch(() => {})
  }, [])

  const phaseIdx    = detectPhaseIdx(logs)
  const srcState    = detectSources(logs)
  const chunk       = detectChunk(logs)
  const batch       = detectBatch(logs)
  const articleProg = detectArticleProgress(logs)
  const hasError    = !!(logs?.includes('FATAL') || logs?.includes('[ERROR]'))
  const isDone      = phaseIdx === PHASES.length - 1

  if (!isRunning && phaseIdx < 0 && !hasError && !isDone) return null

  const enabledSources = SOURCES.filter(s => cfg == null || cfg[s.cfgKey] !== false)
  const isCollecting   = enabledSources.some(s => srcState[s.id] === 'active')
  const showSources    = phaseIdx === 2 && isCollecting

  const isRunningPhase = phaseIdx === 2 && !isDone
  const showChunkBar   = chunk && chunk.total > 1 && phaseIdx >= 2
  const showBatchInfo  = isRunningPhase && batch && !isCollecting
  const showArticleBar = !!articleProg

  // Activity label shown below phase bar
  let activityLabel = null
  if (isRunningPhase) {
    if (isCollecting)    activityLabel = 'Collecting URLs…'
    else if (batch && articleProg) activityLabel = `Batch ${batch.n}/${batch.total} — Processing articles`
    else if (batch)      activityLabel = `Batch ${batch.n}/${batch.total} — Title relevance filter`
    else                 activityLabel = 'Preparing…'
  }

  return (
    <div className="card" style={{ padding: '16px 20px', marginBottom: 16 }}>

      {/* ── Phase step bar ─────────────────────────────── */}
      <div style={{ display: 'flex', alignItems: 'center', overflowX: 'auto', gap: 0 }}>
        {PHASES.map((phase, i) => {
          const isPast    = isDone ? true : phaseIdx > i
          const isCurrent = !isDone && phaseIdx === i
          const isError   = hasError && isCurrent

          let dotColor
          if (isError)        dotColor = 'var(--danger)'
          else if (isDone)    dotColor = 'var(--accent)'
          else if (isCurrent) dotColor = 'var(--accent2)'
          else if (isPast)    dotColor = 'var(--accent)'
          else                dotColor = 'var(--border-strong)'

          const labelColor = (isPast || isCurrent) ? dotColor : 'var(--text-muted)'
          const lineColor  = isPast ? 'var(--accent)' : 'var(--border)'

          // Running label shows chunk X/Y when in a multi-chunk run
          const label = (phase.id === 'running' && isCurrent && chunk && chunk.total > 1)
            ? `Chunk ${chunk.n}/${chunk.total}`
            : phase.label

          return (
            <div key={phase.id} style={{ display: 'flex', alignItems: 'center', flexShrink: 0 }}>
              <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 5 }}>
                <div style={{
                  width: 10, height: 10, borderRadius: '50%',
                  background: dotColor,
                  boxShadow: (isCurrent && !isError) ? `0 0 8px ${dotColor}` : 'none',
                  animation: (isCurrent && isRunning && !isError) ? 'pulse-dot 1.5s infinite' : 'none',
                  transition: 'background 0.4s ease, box-shadow 0.4s ease',
                  flexShrink: 0,
                }} />
                <div style={{
                  fontSize: 10, fontFamily: 'var(--font-mono)', whiteSpace: 'nowrap',
                  color: labelColor, fontWeight: isCurrent ? 700 : 400,
                  transition: 'color 0.4s ease',
                }}>
                  {label}
                </div>
              </div>
              {i < PHASES.length - 1 && (
                <div style={{
                  width: 24, height: 1, margin: '0 4px', marginBottom: 15,
                  background: lineColor, transition: 'background 0.4s ease', flexShrink: 0,
                }} />
              )}
            </div>
          )
        })}
      </div>

      {/* ── Activity label ─────────────────────────────── */}
      {activityLabel && (
        <div style={{ display: 'flex', alignItems: 'center', gap: 7, marginTop: 12 }}>
          {isRunning && (
            <span style={{
              width: 6, height: 6, borderRadius: '50%',
              background: 'var(--accent2)', display: 'inline-block',
              animation: 'pulse-dot 1.4s infinite', flexShrink: 0,
            }} />
          )}
          <span style={{ fontSize: 11, color: 'var(--text-muted)', fontFamily: 'var(--font-mono)' }}>
            {activityLabel}
          </span>
          {showBatchInfo && (
            <span style={{
              fontSize: 10, fontFamily: 'var(--font-mono)', fontWeight: 700,
              color: 'var(--accent)', background: 'var(--accent-light)',
              padding: '1px 7px', borderRadius: 99,
            }}>
              {batch.n}/{batch.total}
            </span>
          )}
        </div>
      )}

      {/* ── Chunk progress ─────────────────────────────── */}
      {showChunkBar && (
        <div style={{ marginTop: 14 }}>
          <div style={{
            display: 'flex', justifyContent: 'space-between',
            alignItems: 'center', marginBottom: 6,
          }}>
            <span style={{ fontSize: 11, color: 'var(--text-muted)', fontWeight: 500 }}>
              Chunk progress
            </span>
            <span style={{ fontSize: 11, fontFamily: 'var(--font-mono)', color: 'var(--text-subtle)', fontWeight: 600 }}>
              {chunk.n} / {chunk.total}
              <span style={{ color: 'var(--text-muted)', fontWeight: 400, marginLeft: 8 }}>
                {chunk.start} → {chunk.end}
              </span>
            </span>
          </div>
          <Bar value={chunk.n - 1} total={chunk.total} />
        </div>
      )}

      {/* ── Source badges ──────────────────────────────── */}
      {showSources && enabledSources.length > 0 && (
        <div style={{ display: 'flex', gap: 8, marginTop: 12, flexWrap: 'wrap' }}>
          {enabledSources.map(src => {
            const st        = srcState[src.id]
            const isActive  = st === 'active'
            const isDoneSrc = st === 'done'
            const isError   = st === 'error'

            const badgeBg     = isError   ? '#fef2f222'
                              : isActive  ? `${src.color}22`
                              : isDoneSrc ? `${src.color}14`
                              : 'transparent'
            const badgeBorder = isError   ? '#ef444488'
                              : isActive  ? src.color
                              : isDoneSrc ? `${src.color}88`
                              : 'var(--border-strong)'
            const textColor   = isError   ? '#ef4444'
                              : isActive  ? src.color
                              : isDoneSrc ? `${src.color}bb`
                              : 'var(--text-muted)'

            return (
              <div key={src.id} style={{
                display: 'inline-flex', alignItems: 'center', gap: 6,
                padding: '4px 10px', borderRadius: 99,
                border: `1.5px solid ${badgeBorder}`,
                background: badgeBg,
                fontSize: 11, fontWeight: 600, color: textColor,
                transition: 'all 0.3s ease', letterSpacing: '0.02em',
              }}>
                {isActive && (
                  <span style={{
                    width: 6, height: 6, borderRadius: '50%',
                    background: src.color, display: 'inline-block',
                    animation: 'pulse-dot 1.4s infinite', flexShrink: 0,
                  }} />
                )}
                {isError ? `✕ ${src.label}` : isDoneSrc ? `✓ ${src.label}` : src.label}
              </div>
            )
          })}
        </div>
      )}

      {/* ── Article progress bar ───────────────────────── */}
      {showArticleBar && (
        <div style={{ marginTop: 14 }}>
          <div style={{
            display: 'flex', justifyContent: 'space-between',
            alignItems: 'center', marginBottom: 6,
          }}>
            <span style={{ fontSize: 11, color: 'var(--text-muted)', fontWeight: 500 }}>
              Articles in batch
            </span>
            <span style={{ fontSize: 11, fontFamily: 'var(--font-mono)', color: 'var(--text-subtle)', fontWeight: 600 }}>
              {articleProg.n} / {articleProg.total}
            </span>
          </div>
          <Bar value={articleProg.n} total={articleProg.total} />
        </div>
      )}

      <style>{`
        @keyframes pulse-dot {
          0%, 100% { opacity: 1; transform: scale(1); }
          50%       { opacity: 0.5; transform: scale(0.7); }
        }
      `}</style>
    </div>
  )
}
