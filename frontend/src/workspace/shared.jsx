import { createContext, useCallback, useContext, useEffect, useState } from 'react'
import { Link } from 'react-router-dom'
import { AlertCircle, Check, Copy, FolderGit2, LoaderCircle, Search, X } from 'lucide-react'
import { api } from '../api'

export const Session = createContext(null)
export const useWorkspace = () => useContext(Session)
export const route = (tab, params = {}) => {
  const query = new URLSearchParams()
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== '') query.set(k, v)
  }
  return '/app' + (tab ? '/' + tab : '') + (query.size ? '?' + query : '')
}
export const sourceLink = (repo, source) =>
  route('explorer', {
    repo,
    path: source.path,
    sha: source.sha,
    start: source.start_line,
    end: source.end_line,
  })
export const processing = (r) => r?.status === 'queued' || r?.status === 'indexing'
export const fmt = (n) => (n ?? 0).toLocaleString()
export const ago = (value) => {
  if (!value) return 'Never'
  const date = new Date(value)
  const minutes = Math.floor((Date.now() - date.getTime()) / 60000)
  if (minutes < 1) return 'Just now'
  if (minutes < 60) return minutes + ' min ago'
  if (minutes < 1440) return Math.floor(minutes / 60) + ' hr ago'
  return date.toLocaleDateString(undefined, { month: 'short', day: 'numeric', year: 'numeric' })
}

export function useLoad(url, version = '') {
  const [result, setResult] = useState({})
  const [tick, bump] = useState(0)
  const reload = useCallback(() => bump((n) => n + 1), [])
  useEffect(() => {
    if (!url) return
    let active = true
    async function load() {
      try {
        const data = await api(url)
        if (active) setResult({ url, version, data })
      } catch (err) {
        if (active)
          setResult((old) => ({
            url,
            version,
            error: err.message,
            data: old.url === url && old.version === version ? old.data : undefined,
          }))
      }
    }
    load()
    return () => {
      active = false
    }
  }, [url, version, tick])
  const current = url && result.url === url && result.version === version ? result : {}
  const update = (fn) => setResult((old) => ({ ...old, data: fn(old.data ?? []) }))
  return { data: current.data, error: current.error, loading: Boolean(url && !current.url), reload, update }
}

export function Loader({ text = 'Loading' }) {
  return (
    <div className="ws-loading" role="status">
      <LoaderCircle size={17} className="ws-spin" /> {text}…
    </div>
  )
}
export function Skeleton() {
  return (
    <div aria-label="Loading" role="status" className="ws-skeleton">
      <i />
      <i />
      <i />
    </div>
  )
}
export function ErrorBox({ error, reload }) {
  if (!error) return null
  return (
    <div role="alert" className="ws-error">
      <AlertCircle size={17} />
      <span>{error}</span>
      {reload && (
        <button type="button" onClick={reload} className="ws-link">
          Retry
        </button>
      )}
    </div>
  )
}
export function Empty({ icon: Icon = FolderGit2, title, children, action }) {
  return (
    <div className="ws-empty">
      <span className="ws-icon">
        <Icon size={23} />
      </span>
      <h3>{title}</h3>
      {children && <p>{children}</p>}
      {action}
    </div>
  )
}
export function RepoGate({ children }) {
  const { repo, repos } = useWorkspace()
  if (!repo)
    return (
      <div className="ws-panel">
        <Empty
          title="Connect your first repository"
          action={
            <Link className="ws-btn primary" to={route('connect')}>
              Connect repository
            </Link>
          }
        >
          Import a project from GitHub or upload a ZIP file to get started.
        </Empty>
      </div>
    )
  if (repo.status !== 'ready')
    return (
      <div className="ws-panel">
        <Empty
          title={processing(repo) ? 'Indexing ' + repo.name : 'Indexing failed'}
          action={
            <Link className="ws-btn" to={route('repositories/' + repo.id)}>
              View repository
            </Link>
          }
        >
          {processing(repo)
            ? repo.progress + '% complete. This page will update automatically.'
            : repo.error || 'Try reindexing your project.'}
          {repos.some((r) => r.status === 'ready') ? ' You can switch repositories above.' : ''}
        </Empty>
      </div>
    )
  return children
}
export function SearchBox({ placeholder, value, onChange }) {
  return (
    <label className="ws-search">
      <Search size={16} />
      <input
        type="search"
        aria-label={placeholder}
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
    </label>
  )
}
export function CopyButton({ value, label = 'Copy' }) {
  const [copied, setCopied] = useState(false)
  const { notify } = useWorkspace()
  useEffect(() => {
    if (copied) {
      const timer = setTimeout(() => setCopied(false), 1800)
      return () => clearTimeout(timer)
    }
  }, [copied])
  async function copy() {
    try {
      await navigator.clipboard.writeText(value)
      setCopied(true)
    } catch {
      notify('Clipboard access is unavailable. Select and copy the text manually.', true)
    }
  }
  return (
    <button type="button" className="ws-btn small" onClick={copy}>
      {copied ? <Check /> : <Copy />}
      {copied ? 'Copied' : label}
    </button>
  )
}
export function Confirm({ title, description, action = 'Delete', onConfirm, onCancel }) {
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  async function submit() {
    setBusy(true)
    try {
      await onConfirm()
      onCancel()
    } catch (e) {
      setError(e.message)
      setBusy(false)
    }
  }
  return (
    <dialog
      ref={(el) => {
        if (el && !el.open) el.showModal()
      }}
      className="ws-dialog"
      onCancel={(e) => {
        e.preventDefault()
        if (!busy) onCancel()
      }}
    >
      <div className="ws-row">
        <h2>{title}</h2>
        <button type="button" className="ws-round" aria-label="Cancel" onClick={onCancel} disabled={busy}>
          <X />
        </button>
      </div>
      <p>{description}</p>
      <ErrorBox error={error} />
      <div className="ws-actions">
        <button type="button" className="ws-btn" disabled={busy} onClick={onCancel}>
          Cancel
        </button>
        <button type="button" className="ws-btn red" disabled={busy} onClick={submit}>
          {busy ? 'Working…' : action}
        </button>
      </div>
    </dialog>
  )
}
