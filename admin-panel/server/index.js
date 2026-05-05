const express = require('express')
const cors    = require('cors')
const fs      = require('fs')
const path    = require('path')
const { spawn } = require('child_process')

// ── Paths ─────────────────────────────────────────────────────────────────
const SCRAPER_DIR  = 'D:\\Automation\\NewsAutomation'
const CONFIG_PATH  = path.join(SCRAPER_DIR, 'config.json')
const JOB_PATH     = path.join(SCRAPER_DIR, 'job.json')
const LOG_PATH     = path.join(SCRAPER_DIR, 'run_log.txt')      // full history — never cleared by UI
const UI_LOG_PATH  = path.join(SCRAPER_DIR, 'current_run.log')  // current run only — shown in UI
const ENV_PATH     = path.join(SCRAPER_DIR, '.env')
const PYTHON_CMD   = 'python'
const SCRAPER_FILE = 'Scraper.py'

// Load .env from scraper directory into process.env
require('dotenv').config({ path: ENV_PATH })

const app = express()
app.use(cors())
app.use(express.json())

// Keys that live in .env — never sent to or stored by the config endpoint
const SECRET_KEYS = ['openai_api_key', 'ai_api_key']

// ── Scraper state ──────────────────────────────────────────────────────────
let scraperProcess = null
let scraperStatus  = {
  running:    false,
  startedAt:  null,
  finishedAt: null,
  exitCode:   null,
  error:      null,
  job:        null,
}

// ── Atomic file writer ────────────────────────────────────────────────────
function writeFile(filePath, content) {
  fs.writeFileSync(filePath, content, 'utf-8')
}

// Update or append a key=value line in a .env file string
function setEnvVar(content, key, value) {
  const pattern = new RegExp(`^${key}=.*$`, 'm')
  if (pattern.test(content)) {
    return content.replace(pattern, `${key}=${value}`)
  }
  return content + (content.endsWith('\n') ? '' : '\n') + `${key}=${value}\n`
}

// Ensure job.json exists once at startup
if (!fs.existsSync(JOB_PATH)) {
  fs.writeFileSync(JOB_PATH, JSON.stringify({ topic: '', columns: [], start_date: '' }, null, 2), 'utf-8')
}

// ── GET config (secrets stripped) ─────────────────────────────────────────
app.get('/api/config', (req, res) => {
  try {
    const raw = JSON.parse(fs.readFileSync(CONFIG_PATH, 'utf-8'))
    SECRET_KEYS.forEach(k => delete raw[k])
    res.json(raw)
  } catch (e) {
    res.status(500).json({ error: `Could not read config: ${e.message}` })
  }
})

// ── SAVE config (secrets blocked) ─────────────────────────────────────────
app.post('/api/config', (req, res) => {
  try {
    const current = JSON.parse(fs.readFileSync(CONFIG_PATH, 'utf-8'))
    const body    = { ...req.body }
    SECRET_KEYS.forEach(k => delete body[k])   // never write keys to config.json
    const updated = { ...current, ...body }
    writeFile(CONFIG_PATH, JSON.stringify(updated, null, 2))
    res.json({ success: true })
  } catch (e) {
    res.status(500).json({ error: `Could not save config: ${e.message}` })
  }
})

// ── GET credentials (masked) ───────────────────────────────────────────────
app.get('/api/credentials', (req, res) => {
  const openaiKey = process.env.OPENAI_API_KEY || ''
  const aiKey     = process.env.AI_API_KEY     || ''
  res.json({
    openai_key_set:  !!openaiKey,
    ai_key_set:      !!aiKey,
    openai_key_hint: openaiKey ? `${openaiKey.slice(0, 8)}••••••••${openaiKey.slice(-4)}` : '',
    ai_key_hint:     aiKey     ? `${'•'.repeat(12)}${aiKey.slice(-4)}` : '',
  })
})

// ── SAVE credentials to .env ───────────────────────────────────────────────
app.post('/api/credentials', (req, res) => {
  const { openai_api_key, ai_api_key } = req.body
  try {
    let env = fs.existsSync(ENV_PATH) ? fs.readFileSync(ENV_PATH, 'utf-8') : ''

    if (openai_api_key && openai_api_key.trim()) {
      env = setEnvVar(env, 'OPENAI_API_KEY', openai_api_key.trim())
      process.env.OPENAI_API_KEY = openai_api_key.trim()
    }
    if (ai_api_key && ai_api_key.trim()) {
      env = setEnvVar(env, 'AI_API_KEY', ai_api_key.trim())
      process.env.AI_API_KEY = ai_api_key.trim()
    }

    writeFile(ENV_PATH, env)
    res.json({ success: true })
  } catch (e) {
    res.status(500).json({ error: `Could not save credentials: ${e.message}` })
  }
})

// ── GET logs — reads current_run.log (UI view, current run only) ──────────
app.get('/api/logs', (req, res) => {
  try {
    if (!fs.existsSync(UI_LOG_PATH)) return res.json({ logs: '' })
    const lines = fs.readFileSync(UI_LOG_PATH, 'utf-8').split('\n')
    res.json({ logs: lines.slice(-600).join('\n') })
  } catch (e) {
    res.status(500).json({ error: `Could not read logs: ${e.message}` })
  }
})

// ── CLEAR logs — clears only the UI log (run_log.txt history is preserved) ─
app.delete('/api/logs', (req, res) => {
  try {
    if (fs.existsSync(UI_LOG_PATH)) writeFile(UI_LOG_PATH, '')
    res.json({ success: true })
  } catch (e) {
    res.status(500).json({ error: `Could not clear logs: ${e.message}` })
  }
})

// ── GET status ─────────────────────────────────────────────────────────────
app.get('/api/run/status', (req, res) => res.json(scraperStatus))

// ── START run ──────────────────────────────────────────────────────────────
app.post('/api/run/start', (req, res) => {
  if (scraperStatus.running) {
    return res.status(400).json({ error: 'Scraper is already running' })
  }

  const { topic, columns, start_date } = req.body
  if (!topic || !columns?.length || !start_date) {
    return res.status(400).json({ error: 'Missing required fields: topic, columns, start_date' })
  }

  const job = { topic, columns, start_date }

  try {
    scraperProcess = spawn(PYTHON_CMD, [SCRAPER_FILE], {
      cwd:   SCRAPER_DIR,
      shell: true,
      // process.env already contains OPENAI_API_KEY and AI_API_KEY from dotenv
      env:   { ...process.env, SCRAPER_JOB: JSON.stringify(job) },
    })

    scraperStatus = {
      running:    true,
      startedAt:  new Date().toISOString(),
      finishedAt: null,
      exitCode:   null,
      error:      null,
      job,
    }

    scraperProcess.on('close', (code) => {
      scraperStatus = {
        ...scraperStatus,
        running:    false,
        finishedAt: new Date().toISOString(),
        exitCode:   code,
        error:      code !== 0 ? `Exited with code ${code}` : null,
      }
      scraperProcess = null
    })

    scraperProcess.on('error', (err) => {
      scraperStatus = {
        ...scraperStatus,
        running:    false,
        finishedAt: new Date().toISOString(),
        exitCode:   -1,
        error:      err.message,
      }
      scraperProcess = null
    })

    res.json({ success: true, status: scraperStatus })
  } catch (e) {
    scraperStatus.running = false
    res.status(500).json({ error: `Failed to start: ${e.message}` })
  }
})

// ── STOP run ───────────────────────────────────────────────────────────────
app.post('/api/run/stop', (req, res) => {
  if (!scraperStatus.running || !scraperProcess) {
    return res.status(400).json({ error: 'Scraper is not running' })
  }
  try {
    scraperProcess.kill('SIGTERM')
    scraperStatus = {
      ...scraperStatus,
      running:    false,
      finishedAt: new Date().toISOString(),
      exitCode:   -1,
      error:      'Stopped manually',
    }
    scraperProcess = null
    res.json({ success: true })
  } catch (e) {
    res.status(500).json({ error: `Failed to stop: ${e.message}` })
  }
})

// ── Health ─────────────────────────────────────────────────────────────────
app.get('/api/health', (req, res) => res.json({ status: 'ok' }))

app.listen(4000, () => console.log('Admin API running on http://localhost:4000'))
