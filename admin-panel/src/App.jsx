import { BrowserRouter, Routes, Route, NavLink } from 'react-router-dom'
import { useEffect, useState } from 'react'
import { Play, ScrollText, Settings, Zap, ChevronLeft, ChevronRight } from 'lucide-react'
import Dashboard    from './pages/Dashboard'
import Status       from './pages/Logs'
import SettingsPage from './pages/Settings'
import { configApi } from './api/configApi'
import './App.css'

const NAV = [
  { to: '/',         icon: Play,       label: 'New Run'  },
  { to: '/logs',     icon: ScrollText, label: 'Status'   },
  { to: '/settings', icon: Settings,   label: 'Settings' },
]

export default function App() {
  const [online,    setOnline]    = useState(null)
  const [collapsed, setCollapsed] = useState(false)

  useEffect(() => {
    configApi.getStatus()
      .then(() => setOnline(true))
      .catch(() => setOnline(false))
  }, [])

  return (
    <BrowserRouter>
      <div className="app-shell">

        {/* ── Sidebar ─────────────────────────────────────── */}
        <aside className={`sidebar${collapsed ? ' sidebar-collapsed' : ''}`}>

          {/* Logo */}
          <div className="sidebar-logo">
            <div className="logo-icon-wrap">
              <Zap size={16} color="#fff" strokeWidth={2.5} />
            </div>
            {!collapsed && (
              <div className="logo-text">
                <div className="logo-title">News Tracker</div>
                <div className="logo-sub">AI Automation</div>
              </div>
            )}
          </div>

          {/* Nav */}
          <nav className="sidebar-nav">
            {NAV.map(({ to, icon: Icon, label }) => (
              <NavLink
                key={to} to={to} end={to === '/'}
                className={({ isActive }) => `nav-item${isActive ? ' active' : ''}`}
                title={collapsed ? label : undefined}
              >
                <Icon size={15} />
                {!collapsed && <span className="nav-label">{label}</span>}
              </NavLink>
            ))}
          </nav>

          {/* Footer */}
          <div className="sidebar-footer">
            <button
              className="sidebar-collapse-btn"
              onClick={() => setCollapsed(c => !c)}
              title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            >
              {collapsed ? <ChevronRight size={13} /> : <ChevronLeft size={13} />}
            </button>
            {!collapsed && (
              <div className="sidebar-footer-status">
                <div className={`sidebar-footer-dot${online === false ? ' offline' : ''}`} />
                <span className="sidebar-footer-text">
                  {online === null ? 'connecting…' : online ? 'online' : 'offline'}
                </span>
              </div>
            )}
          </div>
        </aside>

        {/* ── Main ────────────────────────────────────────── */}
        <main className="main-content">
          <Routes>
            <Route path="/"          element={<Dashboard />}    />
            <Route path="/logs"      element={<Status />}       />
            <Route path="/settings"  element={<SettingsPage />} />
          </Routes>
        </main>

      </div>
    </BrowserRouter>
  )
}
