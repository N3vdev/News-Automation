import { useEffect, useState } from 'react'
import { configApi } from '../api/configApi'
import { Plus, Trash2, Save, ChevronDown, ChevronUp } from 'lucide-react'

const TABS = ['Keywords', 'Scraper', 'AI & Prompt', 'Fields', 'Rules', 'Sources', 'Raw JSON']

export default function ControlPanel() {
  const [cfg, setCfg] = useState(null)
  const [activeTab, setActiveTab] = useState('Keywords')
  const [saving, setSaving] = useState(false)
  const [saved, setSaved] = useState(false)
  const [error, setError] = useState(null)
  const [rawJson, setRawJson] = useState('')
  const [jsonError, setJsonError] = useState(null)
  const [expandedField, setExpandedField] = useState(null)

  useEffect(() => {
    configApi.getConfig().then(c => {
      setCfg(c)
      setRawJson(JSON.stringify(c, null, 2))
    }).catch(() => setError('Cannot connect to server'))
  }, [])

  const save = async (overrideCfg) => {
    const toSave = overrideCfg || cfg
    setSaving(true)
    setError(null)
    try {
      await configApi.saveConfig(toSave)
      setSaved(true)
      setTimeout(() => setSaved(false), 2000)
    } catch {
      setError('Failed to save')
    }
    setSaving(false)
  }

  const saveRaw = () => {
    try {
      const parsed = JSON.parse(rawJson)
      setCfg(parsed)
      save(parsed)
      setJsonError(null)
    } catch (e) {
      setJsonError(`Invalid JSON: ${e.message}`)
    }
  }

  const updatePromptField = (index, key, value) => {
    const fields = [...cfg.prompt_schema.fields]
    fields[index] = { ...fields[index], [key]: value }
    setCfg({ ...cfg, prompt_schema: { ...cfg.prompt_schema, fields } })
  }

  if (error && !cfg) return <div style={{ color: 'var(--danger)', padding: 20 }}>{error}</div>
  if (!cfg) return <div style={{ color: 'var(--text-muted)', padding: 40 }}>Loading...</div>

  return (
    <div>
      <div className="page-header" style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start' }}>
        <div>
          <div className="page-title">Control Panel</div>
          <div className="page-sub">Full control over config.json — changes apply on next scraper run</div>
        </div>
        <button className="btn btn-primary" onClick={() => save()} disabled={saving}>
          <Save size={14} />
          {saving ? 'Saving...' : saved ? '✓ Saved' : 'Save Changes'}
        </button>
      </div>

      {error && <div style={{ color: 'var(--danger)', marginBottom: 12, fontSize: 13 }}>⚠ {error}</div>}

      {/* Tabs */}
      <div style={{ display: 'flex', gap: 2, borderBottom: '1px solid var(--border)', marginBottom: 20, flexWrap: 'wrap' }}>
        {TABS.map(tab => (
          <button key={tab} onClick={() => setActiveTab(tab)} style={{
            background: 'none', padding: '10px 14px', fontSize: 12, fontWeight: 600, borderRadius: 0,
            color: activeTab === tab ? 'var(--accent)' : 'var(--text-muted)',
            borderBottom: activeTab === tab ? '2px solid var(--accent)' : '2px solid transparent',
            marginBottom: -1,
          }}>{tab}</button>
        ))}
      </div>

      {/* ── Keywords ─────────────────────────────────────── */}
      {activeTab === 'Keywords' && (
        <div className="card">
          <div className="card-title">Search Keywords ({cfg.keywords.length})</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 12 }}>
            {cfg.keywords.map((kw, i) => (
              <div key={i} style={{ display: 'flex', gap: 8 }}>
                <span style={{ color: 'var(--accent)', fontFamily: 'var(--font-mono)', fontSize: 11, alignSelf: 'center', minWidth: 24 }}>#{i+1}</span>
                <input value={kw} onChange={e => {
                  const kws = [...cfg.keywords]; kws[i] = e.target.value
                  setCfg({ ...cfg, keywords: kws })
                }} />
                <button className="btn btn-danger" style={{ padding: '8px 12px', flexShrink: 0 }}
                  onClick={() => setCfg({ ...cfg, keywords: cfg.keywords.filter((_, j) => j !== i) })}>
                  <Trash2 size={14} />
                </button>
              </div>
            ))}
          </div>
          <button className="btn btn-ghost" onClick={() => setCfg({ ...cfg, keywords: [...cfg.keywords, ''] })}>
            <Plus size={14} /> Add Keyword
          </button>
        </div>
      )}

      {/* ── Scraper Settings ──────────────────────────────── */}
      {activeTab === 'Scraper' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="card">
            <div className="card-title">Collection Settings</div>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
              <F label="Max Articles per Keyword"><input type="number" min={1} max={100} value={cfg.max_articles_per_keyword} onChange={e => setCfg({ ...cfg, max_articles_per_keyword: +e.target.value })} /></F>
              <F label="Days Back"><input type="number" min={1} max={30} value={cfg.days_back} onChange={e => setCfg({ ...cfg, days_back: +e.target.value })} /></F>
              <F label="Request Delay (seconds)"><input type="number" min={0} max={30} value={cfg.request_delay_seconds} onChange={e => setCfg({ ...cfg, request_delay_seconds: +e.target.value })} /></F>
              <F label="Max Article Text (chars)"><input type="number" value={cfg.max_article_text_chars} onChange={e => setCfg({ ...cfg, max_article_text_chars: +e.target.value })} /></F>
              <F label="Min Article Text (chars)"><input type="number" value={cfg.min_article_text_chars} onChange={e => setCfg({ ...cfg, min_article_text_chars: +e.target.value })} /></F>
              <F label="Min Fallback Text (chars)"><input type="number" value={cfg.min_fallback_text_chars} onChange={e => setCfg({ ...cfg, min_fallback_text_chars: +e.target.value })} /></F>
            </div>
          </div>
          <div className="card">
            <div className="card-title">File Paths</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <F label="Log File"><input value={cfg.log_file} onChange={e => setCfg({ ...cfg, log_file: e.target.value })} /></F>
              <F label="Raw Article File"><input value={cfg.raw_article_file} onChange={e => setCfg({ ...cfg, raw_article_file: e.target.value })} /></F>
            </div>
          </div>
          <div className="card">
            <div className="card-title">Duplicate Detection</div>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
              <F label="Fuzzy Match Threshold (%)" hint="85 = recommended">
                <input type="number" min={50} max={100} value={cfg.duplicate_detection?.fuzzy_match_threshold ?? 85}
                  onChange={e => setCfg({ ...cfg, duplicate_detection: { ...cfg.duplicate_detection, fuzzy_match_threshold: +e.target.value } })} />
              </F>
            </div>
          </div>
        </div>
      )}

      {/* ── AI & Prompt ───────────────────────────────────── */}
      {activeTab === 'AI & Prompt' && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 16 }}>
          <div className="card">
            <div className="card-title">AI Model</div>
            <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: 16 }}>
              <F label="Model" hint="e.g. gpt-4o-mini, gpt-4o">
                <input value={cfg.ai_model} onChange={e => setCfg({ ...cfg, ai_model: e.target.value })} placeholder="gpt-4o-mini" />
              </F>
            </div>
          </div>

          <div className="card">
            <div className="card-title">Prompt — Persona & Task</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 12 }}>
              <F label="Persona">
                <textarea rows={2} value={cfg.prompt_schema?.persona ?? ''}
                  onChange={e => setCfg({ ...cfg, prompt_schema: { ...cfg.prompt_schema, persona: e.target.value } })} />
              </F>
              <F label="Task">
                <textarea rows={2} value={cfg.prompt_schema?.task ?? ''}
                  onChange={e => setCfg({ ...cfg, prompt_schema: { ...cfg.prompt_schema, task: e.target.value } })} />
              </F>
            </div>
          </div>

          <div className="card">
            <div className="card-title">Output Instructions</div>
            <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 12 }}>
              {(cfg.prompt_schema?.output_instructions ?? []).map((instr, i) => (
                <div key={i} style={{ display: 'flex', gap: 8 }}>
                  <input value={instr} onChange={e => {
                    const arr = [...cfg.prompt_schema.output_instructions]; arr[i] = e.target.value
                    setCfg({ ...cfg, prompt_schema: { ...cfg.prompt_schema, output_instructions: arr } })
                  }} />
                  <button className="btn btn-danger" style={{ padding: '8px 12px', flexShrink: 0 }}
                    onClick={() => {
                      const arr = cfg.prompt_schema.output_instructions.filter((_, j) => j !== i)
                      setCfg({ ...cfg, prompt_schema: { ...cfg.prompt_schema, output_instructions: arr } })
                    }}><Trash2 size={14} /></button>
                </div>
              ))}
            </div>
            <button className="btn btn-ghost" onClick={() => setCfg({
              ...cfg, prompt_schema: { ...cfg.prompt_schema, output_instructions: [...(cfg.prompt_schema?.output_instructions ?? []), ''] }
            })}><Plus size={14} /> Add Instruction</button>
          </div>

          <div className="card">
            <div className="card-title">Article Template</div>
            <textarea rows={4} value={cfg.prompt_schema?.article_template ?? ''}
              onChange={e => setCfg({ ...cfg, prompt_schema: { ...cfg.prompt_schema, article_template: e.target.value } })}
              style={{ fontFamily: 'var(--font-mono)', fontSize: 12 }} />
          </div>
        </div>
      )}

      {/* ── Fields ────────────────────────────────────────── */}
      {activeTab === 'Fields' && (
        <div className="card">
          <div className="card-title">Extraction Fields ({cfg.prompt_schema?.fields?.length ?? 0})</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 6 }}>
            {(cfg.prompt_schema?.fields ?? []).map((field, i) => (
              <div key={i} style={{ border: '1px solid var(--border)', borderRadius: 'var(--radius)', overflow: 'hidden' }}>
                <div
                  style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', padding: '10px 14px', cursor: 'pointer', background: expandedField === i ? 'var(--surface2)' : 'transparent' }}
                  onClick={() => setExpandedField(expandedField === i ? null : i)}
                >
                  <span style={{ fontFamily: 'var(--font-mono)', fontSize: 12, color: 'var(--accent)' }}>{field.key}</span>
                  <div style={{ display: 'flex', gap: 8, alignItems: 'center' }}>
                    <button className="btn btn-danger" style={{ padding: '4px 8px' }}
                      onClick={e => { e.stopPropagation(); const f = cfg.prompt_schema.fields.filter((_, j) => j !== i); setCfg({ ...cfg, prompt_schema: { ...cfg.prompt_schema, fields: f } }) }}>
                      <Trash2 size={12} />
                    </button>
                    {expandedField === i ? <ChevronUp size={14} /> : <ChevronDown size={14} />}
                  </div>
                </div>
                {expandedField === i && (
                  <div style={{ padding: '12px 14px', borderTop: '1px solid var(--border)', display: 'flex', flexDirection: 'column', gap: 10 }}>
                    <F label="Key (field name)">
                      <input value={field.key} onChange={e => updatePromptField(i, 'key', e.target.value)} style={{ fontFamily: 'var(--font-mono)', fontSize: 12 }} />
                    </F>
                    <F label="Description">
                      <textarea rows={3} value={field.description} onChange={e => updatePromptField(i, 'description', e.target.value)} />
                    </F>
                  </div>
                )}
              </div>
            ))}
          </div>
          <div style={{ marginTop: 12 }}>
            <button className="btn btn-ghost" onClick={() => setCfg({
              ...cfg, prompt_schema: { ...cfg.prompt_schema, fields: [...(cfg.prompt_schema?.fields ?? []), { key: '', description: '' }] }
            })}><Plus size={14} /> Add Field</button>
          </div>
        </div>
      )}

      {/* ── Rules ─────────────────────────────────────────── */}
      {activeTab === 'Rules' && (
        <div className="card">
          <div className="card-title">Prompt Rules ({cfg.prompt_schema?.rules?.length ?? 0})</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 12 }}>
            {(cfg.prompt_schema?.rules ?? []).map((rule, i) => (
              <div key={i} style={{ display: 'flex', gap: 8, alignItems: 'flex-start' }}>
                <span style={{ color: 'var(--accent)', fontFamily: 'var(--font-mono)', fontSize: 11, marginTop: 10, minWidth: 20 }}>{i+1}.</span>
                <textarea rows={2} value={rule} onChange={e => {
                  const rules = [...cfg.prompt_schema.rules]; rules[i] = e.target.value
                  setCfg({ ...cfg, prompt_schema: { ...cfg.prompt_schema, rules } })
                }} style={{ flex: 1 }} />
                <button className="btn btn-danger" style={{ padding: '8px 12px', flexShrink: 0, marginTop: 2 }}
                  onClick={() => { const rules = cfg.prompt_schema.rules.filter((_, j) => j !== i); setCfg({ ...cfg, prompt_schema: { ...cfg.prompt_schema, rules } }) }}>
                  <Trash2 size={14} />
                </button>
              </div>
            ))}
          </div>
          <button className="btn btn-ghost" onClick={() => setCfg({
            ...cfg, prompt_schema: { ...cfg.prompt_schema, rules: [...(cfg.prompt_schema?.rules ?? []), ''] }
          })}><Plus size={14} /> Add Rule</button>
        </div>
      )}

      {/* ── Sources ───────────────────────────────────────── */}
      {activeTab === 'Sources' && (
        <div className="card">
          <div className="card-title">Additional News Sources</div>
          <div style={{ display: 'flex', flexDirection: 'column', gap: 8, marginBottom: 12 }}>
            {(cfg.additional_sources ?? []).map((src, i) => (
              <div key={i} style={{ display: 'flex', gap: 8 }}>
                <input value={src} onChange={e => {
                  const sources = [...cfg.additional_sources]; sources[i] = e.target.value
                  setCfg({ ...cfg, additional_sources: sources })
                }} />
                <button className="btn btn-danger" style={{ padding: '8px 12px', flexShrink: 0 }}
                  onClick={() => setCfg({ ...cfg, additional_sources: cfg.additional_sources.filter((_, j) => j !== i) })}>
                  <Trash2 size={14} />
                </button>
              </div>
            ))}
          </div>
          <button className="btn btn-ghost" onClick={() => setCfg({ ...cfg, additional_sources: [...(cfg.additional_sources ?? []), ''] })}>
            <Plus size={14} /> Add Source
          </button>
        </div>
      )}

      {/* ── Raw JSON ──────────────────────────────────────── */}
      {activeTab === 'Raw JSON' && (
        <div className="card">
          <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: 12 }}>
            <div className="card-title" style={{ marginBottom: 0 }}>Raw config.json</div>
            <button className="btn btn-primary" onClick={saveRaw}>
              <Save size={13} /> Save Raw JSON
            </button>
          </div>
          {jsonError && <div style={{ color: 'var(--danger)', fontSize: 12, marginBottom: 8 }}>⚠ {jsonError}</div>}
          <textarea
            value={rawJson}
            onChange={e => setRawJson(e.target.value)}
            style={{ fontFamily: 'var(--font-mono)', fontSize: 11, minHeight: 500, lineHeight: 1.6 }}
          />
        </div>
      )}
    </div>
  )
}

function F({ label, hint, children }) {
  return (
    <div>
      <div style={{ fontSize: 12, fontWeight: 600, color: 'var(--text)', marginBottom: hint ? 2 : 6 }}>{label}</div>
      {hint && <div style={{ fontSize: 11, color: 'var(--text-muted)', marginBottom: 6 }}>{hint}</div>}
      {children}
    </div>
  )
}