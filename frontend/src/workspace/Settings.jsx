import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { FolderGit2, Github, Moon, Sun } from 'lucide-react'
import { api } from '../api'
import { ErrorBox, route, useWorkspace } from './shared'
import { geminiNotice, modelPreferences } from './model'

export default function Settings() {
  const { user, setUser, notify, theme, setTheme, initials, repos } = useWorkspace()
  const [params, setParams] = useSearchParams()
  const [name, setName] = useState(user.name)
  const { saved: savedProvider, available } = modelPreferences(user)
  const [selection, setSelection] = useState('')
  const provider = selection === 'evidence' || selection === available ? selection : savedProvider
  const modelLabel = (available || savedProvider) === 'gemini' ? 'Gemini answers' : 'Model answers'
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [passwordError, setPasswordError] = useState('')
  const callback = params.get('github')
  useEffect(() => {
    if (callback) {
      const failed = callback !== 'connected'
      notify(failed ? 'GitHub authorization failed' : 'GitHub connected', failed)
      setParams({}, { replace: true })
    }
  }, [callback, notify, setParams])
  async function save(e) {
    e.preventDefault()
    const form = e.currentTarget
    const data = Object.fromEntries(new FormData(form))
    // A name change must never restore a model preference revoked in another tab.
    if (data.provider === savedProvider) delete data.provider
    setBusy(true)
    setError('')
    setPasswordError('')
    try {
      const updated = await api('/auth/me', { method: 'PATCH', body: data })
      setUser(updated)
      if (data.password) form.reset()
      else setSelection('')
      notify('Settings saved')
    } catch (err) {
      if (data.password) setPasswordError(err.message)
      else setError(err.message)
    } finally {
      setBusy(false)
    }
  }
  async function github() {
    setBusy(true)
    try {
      if (user.github_login) {
        setUser(await api('/github', { method: 'DELETE' }))
        notify('GitHub disconnected')
      } else {
        const { url } = await api('/github/authorize')
        window.location.assign(url)
      }
    } catch (err) {
      notify(err.message, true)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="ws-two ws-settings">
      <form className="ws-panel ws-pad ws-stack" onSubmit={save}>
        <h2>Profile</h2>
        <div className="ws-actions">
          <span className="ws-avatar">{initials}</span>
          <strong>{user.email}</strong>
        </div>
        <label className="ws-field">
          Display name
          <input
            required
            maxLength={80}
            name="name"
            autoComplete="name"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
        </label>
        <h3>AI provider</h3>
        <label className="ws-field">
          Answer preference
          <select
            name="provider"
            value={provider}
            disabled={!available && savedProvider === 'evidence'}
            onChange={(e) => setSelection(e.target.value)}
            aria-describedby="answer-details"
          >
            <option value="evidence">Evidence only</option>
            {available ? (
              <option value={available}>
                {modelLabel} · {user.llm_model}
              </option>
            ) : (
              savedProvider !== 'evidence' && (
                <option value={savedProvider} disabled>
                  {modelLabel} · Paused
                </option>
              )
            )}
          </select>
        </label>
        <small id="answer-details" aria-live="polite">
          {provider === 'evidence' ? (
            <>
              {!available && 'No model is configured. '}
              Use indexed sources without sharing questions, reports or code with a language model.
            </>
          ) : !available ? (
            <>
              Evidence mode is active. {modelLabel} will resume when this provider is available. To opt out,
              select Evidence only and save.
            </>
          ) : provider === 'gemini' ? (
            'This allows Google Gemini to receive your questions, error reports, log excerpts and relevant code.'
          ) : (
            'This allows the model to receive your questions, error reports, log excerpts and relevant code.'
          )}
          {provider === 'gemini' && ' ' + geminiNotice}
        </small>
        <ErrorBox error={error} />
        <button className="ws-btn primary" disabled={busy || !name.trim()}>
          Save changes
        </button>
      </form>
      <div className="ws-stack">
        <section className="ws-panel ws-pad ws-stack">
          <h2>Appearance</h2>
          <div className="ws-tabs">
            {[
              ['light', 'Light', Sun],
              ['dark', 'Dark', Moon],
            ].map(([id, label, Icon]) => (
              <button key={id} type="button" aria-pressed={theme === id} onClick={() => setTheme(id)}>
                <Icon />
                {label}
              </button>
            ))}
          </div>
        </section>
        <section className="ws-panel ws-pad ws-stack">
          <h2>GitHub</h2>
          <div>
            {user.github_login
              ? 'Linked as @' + user.github_login
              : user.github_enabled
                ? 'Connect to access your private repositories.'
                : 'Private GitHub access is unavailable. You can import public repositories or upload a ZIP.'}
          </div>
          {(user.github_enabled || user.github_login) && (
            <button type="button" className="ws-btn" disabled={busy} onClick={github}>
              <Github />
              {user.github_login ? 'Disconnect GitHub' : 'Connect GitHub'}
            </button>
          )}
          <Link className="ws-link" to={route('repositories')}>
            <FolderGit2 />
            Manage repositories ({repos.length})
          </Link>
        </section>
        <form className="ws-panel ws-pad ws-stack" onSubmit={save}>
          <h2>Change password</h2>
          {typeof user.recovery_enabled === 'boolean' && (
            <small>
              {user.recovery_enabled
                ? 'You can request an email reset link from the sign-in page.'
                : 'Email recovery is unavailable. Keep your password in a safe place.'}
            </small>
          )}
          <label className="ws-field">
            Current password
            <input type="password" autoComplete="current-password" required name="current_password" />
          </label>
          <label className="ws-field">
            New password
            <input
              type="password"
              autoComplete="new-password"
              minLength={10}
              maxLength={128}
              required
              placeholder="At least 10 characters"
              name="password"
            />
          </label>
          <ErrorBox error={passwordError} />
          <button className="ws-btn" disabled={busy}>
            Update password
          </button>
        </form>
      </div>
    </div>
  )
}
