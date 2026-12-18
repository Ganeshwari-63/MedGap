import medgapLogo from '../assets/medgap-logo-cropped.png'
import { useCallback, useEffect, useState } from 'react'
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom'
import { Activity, ArrowUpRight, Bell, Boxes, ChevronLeft, ChevronRight, Command, Download, FlaskConical, GitBranch, LayoutDashboard, LogOut, Menu, PackageSearch, Settings, Shield, Truck, UserRound, X } from 'lucide-react'
import { useAuth } from '../context/AuthContext'
import { api } from '../services/api'

const sections = [
  { label: 'WORKSPACE', links: [
    { to: '/', label: 'Overview', icon: LayoutDashboard, end: true },
    { to: '/forecasting', label: 'Forecasting', icon: Activity },
    { to: '/inventory', label: 'Inventory', icon: Boxes },
    { to: '/suppliers', label: 'Suppliers', icon: Truck },
    { to: '/network', label: 'Supplier network', icon: GitBranch },
    { to: '/availability', label: 'Medicine availability', icon: PackageSearch },
    { to: '/recommendations', label: 'Recommendations', icon: FlaskConical },
    { to: '/alerts', label: 'Alerts', icon: Bell },
    { to: '/setup', label: 'Workspace setup', icon: PackageSearch },
  ] },
  { label: 'SYSTEM', links: [
    { to: '/settings', label: 'Settings', icon: Settings },
    { to: '/profile', label: 'Profile', icon: UserRound },
  ] },
]
const titles = { '/': ['Overview', 'Supply intelligence'], '/forecasting': ['Demand forecasting', 'Predict shortages before they happen'], '/inventory': ['Inventory', 'Live stock across your network'], '/suppliers': ['Suppliers', 'Reliability and delivery risk'], '/network': ['Supplier network', 'Understand the connections behind your supply'], '/availability': ['Medicine availability', 'Find stock across nearby sites'], '/recommendations': ['Recommendations', 'The next best replenishment actions'], '/alerts': ['Alerts', 'Signals that need your attention'], '/setup': ['Workspace setup', 'Add your medicines, locations, and supply data'], '/settings': ['Settings', 'Manage your account preferences'], '/profile': ['Your profile', 'Account details and verification'] }

export default function Layout() {
  const [collapsed, setCollapsed] = useState(false)
  const [mobileOpen, setMobileOpen] = useState(false)
  const [health, setHealth] = useState(null)
  const [alertCount, setAlertCount] = useState(0)
  const [liveAlert, setLiveAlert] = useState(null)
  const [installPrompt, setInstallPrompt] = useState(null)
  const location = useLocation()
  const navigate = useNavigate()
  const { user, logout } = useAuth()
  const page = titles[location.pathname] || titles['/']
  const refreshStatus = useCallback(() => {
    api('/api/health').then(setHealth).catch(() => setHealth(null))
    api('/api/alerts?status=open').then(r => setAlertCount(r.items.length)).catch(() => setAlertCount(0))
  }, [])
  useEffect(() => { refreshStatus() }, [location.pathname, refreshStatus])
  useEffect(() => {
    const onRefresh = () => refreshStatus()
    const onTriggered = e => {
      refreshStatus()
      if (e.detail) setLiveAlert(e.detail)
    }
    window.addEventListener('medgap:refresh-alerts', onRefresh)
    window.addEventListener('medgap:alert-triggered', onTriggered)
    window.addEventListener('focus', onRefresh)
    return () => {
      window.removeEventListener('medgap:refresh-alerts', onRefresh)
      window.removeEventListener('medgap:alert-triggered', onTriggered)
      window.removeEventListener('focus', onRefresh)
    }
  }, [refreshStatus])
  useEffect(() => {
    if (!liveAlert) return
    const timer = setTimeout(() => setLiveAlert(null), 8000)
    return () => clearTimeout(timer)
  }, [liveAlert])
  useEffect(() => {
    const onInstallPrompt = e => {
      e.preventDefault()
      setInstallPrompt(e)
    }
    const onInstalled = () => setInstallPrompt(null)
    window.addEventListener('beforeinstallprompt', onInstallPrompt)
    window.addEventListener('appinstalled', onInstalled)
    return () => {
      window.removeEventListener('beforeinstallprompt', onInstallPrompt)
      window.removeEventListener('appinstalled', onInstalled)
    }
  }, [])
  const installApp = async () => {
    if (!installPrompt) return
    installPrompt.prompt()
    await installPrompt.userChoice.catch(() => {})
    setInstallPrompt(null)
  }
  const down = health ? Object.values(health.databases || {}).filter(x => x.status !== 'connected').length : null
  const nav = <>
    <div className="brand"><img className="brand-logo" src={medgapLogo} alt="MedGap" style={{ width: collapsed ? 40 : 72, height: collapsed ? 35 : 62, objectFit: "contain", flexShrink: 0 }} /><button className="collapse-btn" onClick={() => setCollapsed(!collapsed)} title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}>{collapsed ? <ChevronRight size={16} /> : <ChevronLeft size={16} />}</button></div>
    <div className="nav-scroll">{sections.map(section => <div className="nav-section" key={section.label}><span className="nav-label">{section.label}</span>{section.links.map(item => <NavLink key={item.to} to={item.to} end={item.end} className={({ isActive }) => `nav-link ${isActive ? 'active' : ''}`} onClick={() => setMobileOpen(false)} title={item.label}><item.icon size={18} strokeWidth={1.8} /><span>{item.label}</span>{item.to === '/alerts' && alertCount > 0 && <i className="nav-count">{alertCount}</i>}</NavLink>)}</div>)}
      <div className="sidebar-note"><div className="note-icon"><Shield size={16} /></div><div><b>Supply watch</b><p>{down === null ? 'System status is unavailable.' : down ? 'Some connections are offline.' : 'Monitoring active across your network.'}</p><NavLink to="/setup">Manage workspace <ArrowUpRight size={12} /></NavLink></div></div>
    </div>
    <div className="sidebar-profile"><div className="avatar">{(user?.full_name || 'M').split(' ').map(s => s[0]).join('').slice(0, 2).toUpperCase()}</div><div className="profile-label"><b>{user?.full_name || 'MedGap user'}</b><span>Workspace account</span></div><button className="icon-button ghost" onClick={logout} title="Sign out"><LogOut size={17} /></button></div>
  </>
  return <div className={`app-frame ${collapsed ? 'is-collapsed' : ''}`}>
    <aside className={`sidebar ${mobileOpen ? 'mobile-open' : ''}`}>{nav}</aside>
    {mobileOpen && <button className="mobile-backdrop" onClick={() => setMobileOpen(false)} aria-label="Close navigation"><X /></button>}
    <main className="main-shell">
      <header className="topbar"><div className="top-left"><button className="mobile-menu icon-button" onClick={() => setMobileOpen(true)} aria-label="Open navigation"><Menu /></button><div className="crumb"><img className="mobile-brand-logo" src={medgapLogo} alt="MedGap" /><span className="desktop-brand-name">MedGap</span><span className="crumb-slash">/</span><b>{page[0]}</b></div></div><div className="top-actions">{installPrompt && <button className="button button-small button-outline install-app-btn" onClick={installApp}><Download size={14} /><span>Install app</span></button>}<span className={`live-indicator ${down === null || down ? 'degraded' : ''}`}><i />{down === null ? 'Checking systems' : down ? 'System degraded' : 'Systems operational'}</span><button className="icon-button notification-button" onClick={() => navigate('/alerts')} title={alertCount ? `${alertCount} open alert(s)` : 'Alerts'} aria-label="Open alerts"><Bell size={18} />{alertCount > 0 && <span className="bell-badge">{alertCount > 99 ? '99+' : alertCount}</span>}</button><div className="top-avatar">{(user?.full_name || 'M')[0].toUpperCase()}</div></div></header>
      {liveAlert && <div className="live-alert-toast" role="status"><Bell size={16} /><div><b>{liveAlert.title}</b><span>{liveAlert.message}</span></div><button className="button button-small button-outline" onClick={() => { setLiveAlert(null); navigate('/alerts') }}>View alerts</button><button className="icon-button" onClick={() => setLiveAlert(null)} aria-label="Dismiss alert"><X size={15} /></button></div>}
      <div className="page-content"><div className="page-heading"><div><div className="eyebrow">{page[1]}</div><h1>{page[0]}</h1></div></div><Outlet /></div>
      <footer className="footer"><span>MedGap <span className="footer-dot">·</span> Gaps Found Early.</span><span>Your supply workspace</span></footer>
    </main>
  </div>
}
