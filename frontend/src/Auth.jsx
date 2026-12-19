import { useState } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { ArrowRight, ArrowLeft, Eye, EyeOff, LoaderCircle } from 'lucide-react'
import Logo from './Logo'
import { api, needsBackend } from './api'

const copy = {
  login: ['Welcome back', 'Sign in to your CodeMind AI workspace.', 'Sign in'],
  register: ['Create your account', 'Get started with your first repository.', 'Create account'],
  'forgot-password': [
    'Forgot your password?',
    'Enter your email to request a reset link.',
    'Send reset link',
  ],
  'reset-password': [
    'Set a new password',
    'Choose a password with at least 10 characters.',
    'Reset password',
  ],
}
export default function Auth({ mode, setUser }) {
  const [title, subtitle, action] = copy[mode]
  const [busy, setBusy] = useState(false),
    [error, setError] = useState(''),
    [done, setDone] = useState('')
  const [show, reveal] = useState(false)
  const navigate = useNavigate()
  const register = mode === 'register',
    login = mode === 'login',
    reset = mode === 'reset-password'
  const [token] = useState(() => new URLSearchParams(window.location.hash.slice(1)).get('token'))
  async function submit(e) {
    e.preventDefault()
    const body = Object.fromEntries(new FormData(e.currentTarget))
    if (body.name && !body.name.trim()) return setError('Enter your name.')
    if (reset) body.token = token || ''
    setBusy(true)
    setError('')
    try {
      const result = await api('/auth/' + mode, { method: 'POST', body })
      if (login || register) {
        setUser(result)
        navigate('/app', { replace: true })
      } else {
        if (reset) setUser(null)
        setDone(reset ? 'Password updated. Sign in with your new password.' : result.message)
      }
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <main className="cm-auth">
      <Link className="cm-back" to="/">
        <ArrowLeft size={16} /> Home
      </Link>
      <section>
        <Link to="/">
          <Logo />
        </Link>
        <h1>{title}</h1>
        <p>{done || subtitle}</p>
        {needsBackend ? (
          <p role="status">
            This deployment is awaiting API setup. Accounts and repositories are unavailable here.
          </p>
        ) : (
          !done && (
            <form onSubmit={submit}>
              {register && (
                <label>
                  Name
                  <input name="name" required autoComplete="name" placeholder="Your name" maxLength={80} />
                </label>
              )}
              {!reset && (
                <label>
                  Email
                  <input
                    name="email"
                    type="email"
                    autoComplete="email"
                    required
                    placeholder="you@example.com"
                    maxLength={254}
                  />
                </label>
              )}
              {(login || register || reset) && (
                <label>
                  Password
                  <span className="cm-pw">
                    <input
                      name="password"
                      type={show ? 'text' : 'password'}
                      minLength={login ? 1 : 10}
                      maxLength={128}
                      required
                      autoComplete={login ? 'current-password' : 'new-password'}
                      placeholder={login ? 'Your password' : 'At least 10 characters'}
                    />
                    <button
                      type="button"
                      aria-label={show ? 'Hide password' : 'Show password'}
                      onClick={() => reveal(!show)}
                    >
                      {show ? <EyeOff size={18} /> : <Eye size={18} />}
                    </button>
                  </span>
                </label>
              )}
              {login && <Link to="/forgot-password">Forgot password?</Link>}
              {error && <div role="alert">{error}</div>}
              <button className="cm-btn" disabled={busy}>
                {action}
                {busy ? <LoaderCircle size={17} className="cm-spin" /> : <ArrowRight size={17} />}
              </button>
            </form>
          )
        )}
        <p>
          {login ? 'New to CodeMind AI? ' : register ? 'Already have an account? ' : ''}
          <Link to={login ? '/register' : '/login'}>{login ? 'Create an account' : 'Sign in'}</Link>
        </p>
      </section>
    </main>
  )
}
