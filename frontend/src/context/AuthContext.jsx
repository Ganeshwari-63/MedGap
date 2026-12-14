import { createContext, useContext, useEffect, useState } from 'react'
import { api } from '../services/api'

const AuthContext = createContext(null)
export function AuthProvider({ children }) {
  const [user, setUser] = useState(null)
  const [loading, setLoading] = useState(true)
  useEffect(() => {
    if (!localStorage.getItem('medgap_token')) { setLoading(false); return }
    api('/api/auth/me').then(setUser).catch(() => localStorage.removeItem('medgap_token')).finally(() => setLoading(false))
  }, [])
  const accept = (result) => { localStorage.setItem('medgap_token', result.access_token); setUser(result.user) }
  const logout = () => { localStorage.removeItem('medgap_token'); setUser(null) }
  return <AuthContext.Provider value={{ user, loading, accept, logout, setUser }}>{children}</AuthContext.Provider>
}
export const useAuth = () => useContext(AuthContext)
