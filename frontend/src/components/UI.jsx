import { AlertCircle, ArrowDownRight, ArrowUpRight, RefreshCw } from 'lucide-react'

export function Loading({ label = 'Loading live data…' }) { return <div className="loading-box"><RefreshCw className="spin" size={18} />{label}</div> }
export function ErrorBox({ error, onRetry }) { return <div className="error-box"><AlertCircle size={18} /><span>{error || 'Could not load data from the MedGap API.'}</span>{onRetry && <button className="button button-small button-outline" onClick={onRetry}>Retry</button>}</div> }
export function StatCard({ label, value, detail, icon: Icon, tone = 'green', trend }) { return <div className="stat-card"><div className={`stat-icon ${tone}`}>{Icon && <Icon size={18} />}</div><div className="stat-meta"><span>{label}</span><b>{value ?? '—'}</b><small>{trend && <i className={trend > 0 ? 'trend-up' : 'trend-down'}>{trend > 0 ? <ArrowUpRight size={13} /> : <ArrowDownRight size={13} />}{Math.abs(trend)}%</i>}{detail}</small></div></div> }
export function Card({ title, subtitle, action, children, className = '' }) { return <section className={`panel ${className}`}><div className="panel-header"><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div>{action}</div>{children}</section> }
export function RiskPill({ level }) { const value = String(level || 'healthy').toLowerCase(); return <span className={`risk-pill ${value}`}>{level || 'Healthy'}</span> }
export function Empty({ children = 'No records found.' }) { return <div className="empty-state">{children}</div> }
