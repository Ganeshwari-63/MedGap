import medgapLogo from '../assets/medgap-logo-cropped.png'
import { useEffect, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { ArrowRight, CheckCircle2, Eye, EyeOff, LockKeyhole, Mail, ShieldCheck } from 'lucide-react'
import { api } from '../services/api'
import { useAuth } from '../context/AuthContext'

function AuthFrame({ eyebrow, title, description, children, side = true }) {
  return <div className="auth-page"><section className="auth-form-side"><Link className="auth-brand" to="/login"><img src={medgapLogo} alt="MedGap" style={{ width: 108, height: 94, objectFit: "contain" }} /></Link><div className="auth-content"><div className="eyebrow">{eyebrow}</div><h1>{title}</h1><p className="auth-description">{description}</p>{children}</div><div className="auth-footer">© 2026 MedGap <span>·</span> Gaps Found Early.</div></section>{side && <aside className="auth-art"><div className="art-top"><span className="art-chip"><i /> Supply intelligence</span></div><div className="art-main"><div className="art-orbit orbit-one"/><div className="art-orbit orbit-two"/><div className="art-graphic"><div className="art-cross">+</div><div className="art-line line-a"/><div className="art-line line-b"/><div className="art-node node-a"><span>MEDICINES</span><b>—</b></div><div className="art-node node-b"><span>LOCATIONS</span><b>—</b></div><div className="art-node node-c"><span>EARLY SIGNAL</span><b><CheckCircle2 size={18} /> Ready</b></div><div className="art-center"><img src={medgapLogo} alt="MedGap" style={{ width: 84, height: 74, objectFit: 'contain' }} /></div></div><div className="art-caption"><span className="eyebrow">BUILT FOR RESILIENCE</span><h2>See the gap<br />before it happens.</h2><p>Connect inventory, demand, and supplier signals in one clear view.</p></div></div><div className="art-bottom"><span><ShieldCheck size={14} /> Gaps Found Early.</span></div></aside>}</div>
}

function PasswordField({ label = 'Password', value, onChange, placeholder = 'Enter your password' }) {
  const [show, setShow] = useState(false)
  return <label className="field-label">{label ? <span>{label}</span> : null}<span className="input-wrap"><LockKeyhole size={16} /><input required type={show ? 'text' : 'password'} value={value} onChange={onChange} placeholder={placeholder} autoComplete={(label || '').includes('New') ? 'new-password' : 'current-password'} minLength={8} /><button type="button" className="input-action" onClick={() => setShow(!show)} aria-label={show ? 'Hide password' : 'Show password'}>{show ? <EyeOff size={16} /> : <Eye size={16} />}</button></span></label>
}
function AuthNotice({ error, success }) { return error ? <div className="form-notice error">{error}</div> : success ? <div className="form-notice success"><CheckCircle2 size={16} />{success}</div> : null }

export function LoginPage() {
  const [email, setEmail] = useState(''), [password, setPassword] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const { accept } = useAuth(), navigate = useNavigate()
  async function submit(e) { e.preventDefault(); setBusy(true); setError(''); try { accept(await api('/api/auth/login', { method: 'POST', body: JSON.stringify({ email, password }) })); navigate('/') } catch (e) { setError(e.message) } finally { setBusy(false) } }
  return <AuthFrame eyebrow="WELCOME BACK" title="Good to see you." description="Sign in to your supply intelligence workspace."><form className="auth-form" onSubmit={submit}><label className="field-label">Email address<span className="input-wrap"><Mail size={16} /><input required type="email" value={email} onChange={e => setEmail(e.target.value)} autoComplete="email" placeholder="you@organization.com" /></span></label><div className="password-row"><span>Password</span><Link to="/forgot-password">Forgot password?</Link></div><PasswordField label="" value={password} onChange={e => setPassword(e.target.value)} /><AuthNotice error={error} /><button className="button button-primary button-full" disabled={busy}>{busy ? 'Signing in…' : 'Sign in'} <ArrowRight size={17} /></button><div className="auth-switch">New to MedGap? <Link to="/register">Create an account</Link></div></form></AuthFrame>
}

export function RegisterPage() {
  const [name, setName] = useState(''), [email, setEmail] = useState(''), [password, setPassword] = useState(''), [confirm, setConfirm] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  const { accept } = useAuth(), navigate = useNavigate()
  async function submit(e) { e.preventDefault(); setError(''); if (password !== confirm) return setError('Passwords do not match.'); setBusy(true); try { accept(await api('/api/auth/register', { method: 'POST', body: JSON.stringify({ full_name: name, email, password }) })); navigate('/') } catch (e) { setError(e.message) } finally { setBusy(false) } }
  return <AuthFrame eyebrow="GET STARTED" title="Create your account." description="Set up a workspace to explore medicine supply intelligence."><form className="auth-form" onSubmit={submit}><label className="field-label">Full name<span className="input-wrap"><input required value={name} onChange={e => setName(e.target.value)} autoComplete="name" placeholder="Your name" minLength={2} /></span></label><label className="field-label">Email address<span className="input-wrap"><Mail size={16} /><input required type="email" value={email} onChange={e => setEmail(e.target.value)} autoComplete="email" placeholder="you@organization.com" /></span></label><PasswordField label="Password" value={password} onChange={e => setPassword(e.target.value)} placeholder="At least 8 characters" /><PasswordField label="Confirm password" value={confirm} onChange={e => setConfirm(e.target.value)} placeholder="Enter your password again" /><AuthNotice error={error} /><button className="button button-primary button-full" disabled={busy}>{busy ? 'Creating account…' : 'Create account'} <ArrowRight size={17} /></button><div className="auth-switch">Already have an account? <Link to="/login">Sign in</Link></div></form></AuthFrame>
}

export function ForgotPage() {
  const [email, setEmail] = useState(''), [notice, setNotice] = useState(''), [error, setError] = useState(''), [busy, setBusy] = useState(false)
  async function submit(e) { e.preventDefault(); setBusy(true); setError(''); setNotice(''); try { const r = await api('/api/auth/forgot-password', { method: 'POST', body: JSON.stringify({ email }) }); setNotice(r.message) } catch (e) { setError(e.message) } finally { setBusy(false) } }
  return <AuthFrame eyebrow="ACCOUNT RECOVERY" title="Reset your password." description="Enter the email linked to your account and we’ll send a secure reset link."><form className="auth-form" onSubmit={submit}><label className="field-label">Email address<span className="input-wrap"><Mail size={16} /><input required type="email" value={email} onChange={e => setEmail(e.target.value)} placeholder="you@organization.com" /></span></label><AuthNotice error={error} success={notice} />{notice && <a className="text-link local-inbox-link" href="http://localhost:8025" target="_blank" rel="noreferrer">Open the local email inbox <ArrowRight size={14} /></a>}<button className="button button-primary button-full" disabled={busy}>{busy ? 'Sending…' : 'Send reset link'} <ArrowRight size={17} /></button><div className="auth-switch"><Link to="/login">← Back to sign in</Link></div></form></AuthFrame>
}

export function ResetPage() {
  const [params] = useSearchParams(), token = params.get('token') || ''
  const [password, setPassword] = useState(''), [confirm, setConfirm] = useState(''), [error, setError] = useState(''), [success, setSuccess] = useState(''), [busy, setBusy] = useState(false)
  async function submit(e) { e.preventDefault(); setError(''); if (password !== confirm) return setError('Passwords do not match.'); setBusy(true); try { const r = await api('/api/auth/reset-password', { method: 'POST', body: JSON.stringify({ token, password }) }); setSuccess(r.message) } catch (e) { setError(e.message) } finally { setBusy(false) } }
  return <AuthFrame eyebrow="SECURE RESET" title="Choose a new password." description="This one-time link expires after 30 minutes and can only be used once."><form className="auth-form" onSubmit={submit}><PasswordField label="New password" value={password} onChange={e => setPassword(e.target.value)} placeholder="At least 8 characters" /><PasswordField label="Confirm new password" value={confirm} onChange={e => setConfirm(e.target.value)} /><AuthNotice error={error} success={success} />{success ? <Link className="button button-primary button-full center-button" to="/login">Continue to sign in <ArrowRight size={17} /></Link> : <button className="button button-primary button-full" disabled={busy || !token}>{busy ? 'Updating…' : 'Update password'} <ArrowRight size={17} /></button>}</form></AuthFrame>
}

export function VerifyEmailPage() {
  const [params] = useSearchParams(), token = params.get('token') || ''
  const [status, setStatus] = useState('Verifying your email…')
  useEffect(() => { api(`/api/profile/verify-email?token=${encodeURIComponent(token)}`, { method: 'POST' }).then(r => setStatus(r.message)).catch(e => setStatus(e.message)) }, [token])
  return <AuthFrame eyebrow="EMAIL VERIFICATION" title="Confirm your email." description="Your profile email is changed only after you confirm this link."><div className="form-notice success"><CheckCircle2 size={17} />{status}</div><Link className="button button-primary button-full center-button" to="/profile">Return to profile <ArrowRight size={17} /></Link></AuthFrame>
}
