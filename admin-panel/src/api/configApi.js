import axios from 'axios'

const BASE = '/api'

export const configApi = {
  // Config (non-secret settings only)
  getConfig:        ()       => axios.get(`${BASE}/config`).then(r => r.data),
  saveConfig:       (data)   => axios.post(`${BASE}/config`, data).then(r => r.data),

  // Credentials (API keys stored in .env — server never returns raw values)
  getCredentials:   ()       => axios.get(`${BASE}/credentials`).then(r => r.data),
  saveCredentials:  (data)   => axios.post(`${BASE}/credentials`, data).then(r => r.data),

  // Logs
  getLogs:          ()       => axios.get(`${BASE}/logs`).then(r => r.data),
  clearLogs:        ()       => axios.delete(`${BASE}/logs`).then(r => r.data),

  // Run
  getStatus:        ()       => axios.get(`${BASE}/run/status`).then(r => r.data),
  startRun:         (job)    => axios.post(`${BASE}/run/start`, job).then(r => r.data),
  stopScraper:      ()       => axios.post(`${BASE}/run/stop`).then(r => r.data),
}
