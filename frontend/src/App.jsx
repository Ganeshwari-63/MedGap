import { Navigate, Route, Routes } from 'react-router-dom'
import { LoaderCircle } from 'lucide-react'
import { useAuth } from './context/AuthContext'
import Layout from './layouts/Layout'
import { LoginPage, RegisterPage, ForgotPage, ResetPage, VerifyEmailPage } from './pages/AuthPages'
import { DashboardPage, ForecastPage, InventoryPage, SuppliersPage, NetworkPage, AvailabilityPage, RecommendationsPage, AlertsPage, SettingsPage, ProfilePage, SetupPage } from './pages/Pages'

function Protected({ children }) {
  const { user, loading } = useAuth()
  if (loading) return <div className="loading-screen"><LoaderCircle className="spin" /> Connecting to MedGap…</div>
  return user ? children : <Navigate to="/login" replace />
}
function App() {
  return <Routes>
    <Route path="/login" element={<LoginPage />} />
    <Route path="/register" element={<RegisterPage />} />
    <Route path="/forgot-password" element={<ForgotPage />} />
    <Route path="/reset-password" element={<ResetPage />} />
    <Route path="/verify-email" element={<Protected><VerifyEmailPage /></Protected>} />
    <Route path="/" element={<Protected><Layout /></Protected>}>
      <Route index element={<DashboardPage />} />
      <Route path="forecasting" element={<ForecastPage />} />
      <Route path="inventory" element={<InventoryPage />} />
      <Route path="suppliers" element={<SuppliersPage />} />
      <Route path="network" element={<NetworkPage />} />
      <Route path="availability" element={<AvailabilityPage />} />
      <Route path="recommendations" element={<RecommendationsPage />} />
      <Route path="alerts" element={<AlertsPage />} />
      <Route path="setup" element={<SetupPage />} />
      <Route path="settings" element={<SettingsPage />} />
      <Route path="profile" element={<ProfilePage />} />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Route>
  </Routes>
}
export default App
