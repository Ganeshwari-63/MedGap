const API_URL = import.meta.env.VITE_API_URL || 'http://localhost:8000'

export function getToken() { return localStorage.getItem('medgap_token') }
export async function api(path, options = {}) {
  const headers = { 'Content-Type': 'application/json', ...(options.headers || {}) }
  const token = getToken()
  if (token) headers.Authorization = `Bearer ${token}`
  const response = await fetch(`${API_URL}${path}`, { ...options, headers })
  const type = response.headers.get('content-type') || ''
  const payload = type.includes('application/json') ? await response.json() : await response.text()
  if (!response.ok) throw new Error(payload?.detail || payload?.message || `Request failed (${response.status})`)
  return payload
}
export const API_URL_EXPORT = API_URL
