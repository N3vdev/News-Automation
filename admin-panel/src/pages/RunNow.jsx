import { useState, useEffect, useRef } from 'react'
import { configApi } from '../api/configApi'
import { Play, Square, Clock, CheckCircle, AlertCircle, Loader } from 'lucide-react'

export default function RunNow() {
  const [status, setStatus] = useState(null)
  const [error, setError] = useState(null)
  const pollRef = useRef(null)

  const fetchStatus = async () => {
    try {
      const s = await configApi.getStatus()
      setStatus(s)
    } catch {
      setError('Cannot reach server')
    }
  }

  useEffect(() => {
    fetchStatus()
    pollRef.current = setInterval(fetchStatus, 2000)
    return () => clearInterval(pollRef.current)
  }, [])

  const start = async () => {
    setError(null)
    try {
      await configApi.startScraper()
      fetchStatus()
    } catch (e) {
      setError(e.response?.data?.error || 'Failed to start')
    }
  }

  const stop = async () => {
    try {
      await configApi.stopScraper()
      fetchStatus()
    } catch (e) {
      setError(e.response?.data?.error || 'Failed to stop')
    }
  }

  const isRunning = status?.running
  const isDone = !isRunning && status?.finishedAt
  const isSuccess = isDone && status?.exitCode === 0
  const isFailed = isDone && status?.exitCode !== 0

  const fmt = (iso) => iso ? new Date(iso).toLocaleString('en-IN', { hour12: true }) : '—'

  const duration = () => {
    if (!status?.startedAt || !status?.finishedAt) return null
    const ms = new Date(status.finishedAt) - new Date(status.startedAt)
    const s = Math.floor(ms / 1000)
    return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`
  }

  return (
    <div>
      <div className="page-header">
        <div className="page-title">Run Now</div>
        <div className="page-sub">Manually trigger the scraper — status persists until next run</div>
      </div>

      {/* Status card */}
      <div className="card" style={{ maxWidth: 560, marginBottom: 16 }}>
        <div className="card-title">Scraper Status</div>

        <div style={{
          display: 'flex', alignItems: 'center', gap: 12,
          padding: '14px 16px', borderRadius: 'var(--radius)', marginBottom: 20,
          background: isRunning ? 'rgba(0,136,255,0.08)' :
                      isSuccess ? 'rgba(0,255,136,0.08)' :
                      isFailed  ? 'rgba(255,68,102,0.08)' : 'var(--surface2)',
          border: `1px solid ${isRunning ? 'rgba(0,136,255,0.3)' :
                               isSuccess ? 'rgba(0,255,136,0.3)' :
                               isFailed  ? 'rgba(255,68,102,0.3)' : 'var(--border)'}`,
        }}>
          {isRunning && <Loader size={18} style={{ color: 'var(--accent2)', animation: 'spin 1s linear infinite', flexShrink: 0 }} />}
          {isSuccess && <CheckCircle size={18} style={{ color: 'var(--accent)', flexShrink: 0 }} />}
          {isFailed  && <AlertCircle size={18} style={{ color: 'var(--danger)', flexShrink: 0 }} />}
          {!status   && <Clock size={18} style={{ color: 'var(--text-muted)', flexShrink: 0 }} />}

          <div>
            <div style={{ fontWeight: 600, fontSize: 13,
              color: isRunning ? 'var(--accent2)' : isSuccess ? 'var(--accent)' : isFailed ? 'var(--danger)' : 'var(--text-muted)'
            }}>
              {isRunning ? 'Running...' : isSuccess ? 'Completed successfully' : isFailed ? `Failed — ${status.error}` : 'Not running'}
            </div>
            {status?.startedAt && (
              <div style={{ fontSize: 12, color: 'var(--text-muted)', marginTop: 2 }}>
                Started: {fmt(status.startedAt)}
                {duration() && ` · Duration: ${duration()}`}
              </div>
            )}
          </div>
        </div>

        {/* Action buttons */}
        <div style={{ display: 'flex', gap: 10 }}>
          <button
            className="btn btn-primary"
            onClick={start}
            disabled={isRunning}
            style={{ padding: '11px 24px', fontSize: 14 }}
          >
            {isRunning
              ? <><Loader size={15} style={{ animation: 'spin 1s linear infinite' }} /> Running...</>
              : <><Play size={15} /> Run Scraper Now</>
            }
          </button>

          {isRunning && (
            <button className="btn btn-danger" onClick={stop} style={{ padding: '11px 20px' }}>
              <Square size={14} /> Stop
            </button>
          )}
        </div>

        {error && (
          <div style={{ marginTop: 12, color: 'var(--danger)', fontSize: 13 }}>
            ⚠ {error}
          </div>
        )}
      </div>

      {/* Timeline */}
      {status?.startedAt && (
        <div className="card" style={{ maxWidth: 560 }}>
          <div className="card-title">Last Run Details</div>
          <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: 16 }}>
            {[
              ['Started', fmt(status.startedAt)],
              ['Finished', fmt(status.finishedAt)],
              ['Duration', duration() || '—'],
            ].map(([k, v]) => (
              <div key={k}>
                <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 4 }}>{k}</div>
                <div style={{ fontFamily: 'var(--font-mono)', fontSize: 12, color: 'var(--text)' }}>{v}</div>
              </div>
            ))}
          </div>
        </div>
      )}

      <style>{`@keyframes spin { from{transform:rotate(0deg)} to{transform:rotate(360deg)} }`}</style>
    </div>
  )
}