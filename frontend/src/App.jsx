import { lazy, Suspense, useEffect, useState } from 'react'
import { Routes, Route, Navigate, useLocation } from 'react-router-dom'
import { api } from './api'
import Landing from './Landing'
import Auth from './Auth'

const Workspace = lazy(() => import('./workspace/Workspace'))
const loading = (
  <div className="cm-loading" role="status">
    <img src="/mark.svg" width="40" alt="Loading CodeMind" />
  </div>
)

export default function App() {
  const [user, setUser] = useState(undefined)
  const [theme, setTheme] = useState(() => (localStorage.getItem('cm-theme') === 'dark' ? 'dark' : 'light'))
  const [error, setError] = useState('')
  const [attempt, retry] = useState(0)
  const { pathname } = useLocation()
  const publicPage = pathname === '/'
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    localStorage.setItem('cm-theme', theme)
  }, [theme])
  useEffect(() => {
    if (publicPage || user !== undefined) return
    let active = true
    setError('')
    api('/auth/me')
      .then((data) => {
        if (active) setUser(data)
      })
      .catch((e) => {
        if (!active) return
        if (e.status === 401) setUser(null)
        else setError(e.message)
      })
    return () => {
      active = false
    }
  }, [attempt, user, publicPage])
  useEffect(() => {
    const end = () => setUser(null)
    window.addEventListener('session-ended', end)
    return () => window.removeEventListener('session-ended', end)
  }, [])
  async function logout() {
    await api('/auth/logout', { method: 'POST' })
    setUser(null)
  }
  const props = { user, setUser, theme, setTheme, logout }
  return (
    <Routes>
      <Route path="/" element={<Landing {...props} />} />
      {['login', 'register', 'forgot-password', 'reset-password'].map((mode) => (
        <Route
          key={mode}
          path={'/' + mode}
          element={
            user && mode !== 'reset-password' ? (
              <Navigate to="/app" replace />
            ) : (
              <Auth key={mode} mode={mode} {...props} />
            )
          }
        />
      ))}
      <Route
        path="/app/*"
        element={
          user === undefined ? (
            error ? (
              <div className="cm-loading">
                <p role="alert">{error}</p>
                <button className="cm-btn" onClick={() => retry((x) => x + 1)}>
                  Retry
                </button>
              </div>
            ) : (
              loading
            )
          ) : user ? (
            <Suspense fallback={loading}>
              <Workspace {...props} />
            </Suspense>
          ) : (
            <Navigate to="/login" replace />
          )
        }
      />
      <Route path="*" element={<Navigate to="/" replace />} />
    </Routes>
  )
}
