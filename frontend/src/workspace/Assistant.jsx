import { useEffect, useRef, useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import {
  Bug,
  FileUp,
  History,
  MessageCircle,
  Plus,
  Search,
  SendHorizontal,
  SlidersHorizontal,
  Sparkles,
  Trash2,
  X,
} from 'lucide-react'
import { api } from '../api'
import { geminiNotice, modelPreferences } from './model'
import { Confirm, Empty, ErrorBox, Loader, route, Skeleton, useLoad, useWorkspace } from './shared'
import { Answer } from './Code'
import './tools.css'

const questions = [
  'Explain the project architecture.',
  'How does authentication work?',
  'Where are the API routes defined?',
  'How does the app access the database?',
]
const filters = [
  ['path', 'File path'],
  ['language', 'Language'],
  ['function', 'Function'],
  ['class_name', 'Class'],
  ['file_type', 'File extension'],
]

function Chat({ id, refresh }) {
  const { repo, user, initials } = useWorkspace()
  const { activeProvider } = modelPreferences(user)
  const thread = useLoad(id ? '/conversations/' + encodeURIComponent(id) : null)
  const messages = thread.data?.repository_id === repo.id ? thread.data.messages : []
  const [input, setInput] = useState('')
  const [pending, setPending] = useState('')
  const [showFilters, setShowFilters] = useState(false)
  const [selected, setSelected] = useState({})
  const activeFilters = filters.filter(([name]) => selected[name]?.trim())
  const filterSummary = activeFilters
    .map(([name, label]) => `${label} ${selected[name].trim()}`)
    .join(' · ')
  const [error, setError] = useState('')
  const viewport = useRef()
  const field = useRef()
  const active = useRef(true)
  const navigate = useNavigate()
  useEffect(() => {
    active.current = true
    return () => {
      active.current = false
    }
  }, [])
  useEffect(() => {
    if (viewport.current) viewport.current.scrollTop = viewport.current.scrollHeight
  }, [messages.length, pending])
  async function ask(event) {
    event.preventDefault()
    const question = input.trim()
    if (!question || pending) return
    const attrs = Object.fromEntries(activeFilters.map(([name]) => [name, selected[name].trim()]))
    setPending(question)
    setInput('')
    setError('')
    try {
      const { conversation_id } = await api('/chat', {
        method: 'POST',
        body: {
          repository_id: repo.id,
          question,
          conversation_id: id ? Number(id) : undefined,
          filters: attrs,
        },
      })
      refresh()
      if (!active.current) return
      if (!id) navigate(route('chat', { repo: repo.id, conversation: conversation_id }), { replace: true })
      else thread.reload()
    } catch (err) {
      setInput(question)
      setError(err.message)
    } finally {
      setPending('')
    }
  }
  if (thread.loading) return <Skeleton />
  if (thread.error) return <ErrorBox {...thread} />
  if (thread.data && thread.data.repository_id !== repo.id)
    return <ErrorBox error="Conversation unavailable in this repository." />
  return (
    <section className="ws-chat">
      <div className="ws-transcript" ref={viewport} aria-live="polite">
        {!messages.length && !pending && (
          <div className="ws-chat-start">
            <span className="ws-icon">
              <Sparkles />
            </span>
            <h2>Ask about {repo.name}</h2>
            <p>Explore the codebase with references to indexed files and lines.</p>
            <div className="ws-prompts">
              {questions.map((text) => (
                <button
                  type="button"
                  key={text}
                  onClick={() => {
                    setInput(text)
                    field.current?.focus()
                  }}
                >
                  {text}
                </button>
              ))}
            </div>
          </div>
        )}
        {messages.map((m) => (
          <article key={m.id} className="ws-bubble">
            {m.role === 'user' ? (
              <>
                <span className="ws-avatar">{initials}</span>
                <div className="ws-question">{m.content}</div>
              </>
            ) : (
              <>
                <span className="ws-icon">
                  <Sparkles />
                </span>
                <Answer answer={m.content} mode={m.mode} sources={m.sources} />
              </>
            )}
          </article>
        ))}
        {pending && (
          <>
            <div className="ws-bubble">
              <span className="ws-avatar">{initials}</span>
              <div className="ws-question">{pending}</div>
            </div>
            <Loader text="Searching the repository" />
          </>
        )}
      </div>
      <form className="ws-composer" onSubmit={ask}>
        <ErrorBox error={error} />
        {showFilters && (
          <div className="ws-actions">
            {filters.map(([name, label]) => (
              <input
                key={name}
                value={selected[name] || ''}
                disabled={Boolean(pending)}
                onChange={(e) => setSelected({ ...selected, [name]: e.target.value })}
                maxLength={120}
                aria-label={label}
                placeholder={label}
              />
            ))}
          </div>
        )}
        {activeFilters.length > 0 && (
          <div className="ws-chat-scope">
            <strong>{activeFilters.length === 1 ? '1 filter' : `${activeFilters.length} filters`}</strong>
            <span className="ws-grow ws-truncate" id="chat-filter-summary" title={filterSummary}>
              {filterSummary}
            </span>
            <button
              type="button"
              className="ws-link"
              disabled={Boolean(pending)}
              aria-label="Clear source filters"
              onClick={() => {
                setSelected({})
                field.current?.focus()
              }}
            >
              <X aria-hidden="true" />
              Clear
            </button>
          </div>
        )}
        <div className="ws-prompt">
          <button
            className="ws-round"
            disabled={Boolean(pending)}
            type="button"
            aria-label="Filter sources"
            aria-expanded={showFilters}
            data-active={activeFilters.length > 0}
            onClick={() => setShowFilters(!showFilters)}
          >
            <SlidersHorizontal />
          </button>
          <textarea
            rows="2"
            value={input}
            maxLength={4000}
            disabled={Boolean(pending)}
            aria-label="Ask about your code"
            aria-describedby={filterSummary ? 'chat-filter-summary' : undefined}
            placeholder="Ask about your code…"
            onChange={(e) => setInput(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
                e.preventDefault()
                e.currentTarget.form.requestSubmit()
              }
            }}
            ref={field}
          />
          <button
            className="ws-btn primary"
            aria-label="Send question"
            disabled={!input.trim() || Boolean(pending)}
          >
            <SendHorizontal />
          </button>
        </div>
        <small>
          {!activeProvider
            ? 'Evidence mode · Indexed code and references'
            : 'Model ' + user.llm_model + ' · Verify answers against the sources'}
          {activeProvider === 'gemini' && '. ' + geminiNotice}
        </small>
      </form>
    </section>
  )
}
function Conversations() {
  const { repo, notify } = useWorkspace()
  const [params] = useSearchParams()
  const id = /^[1-9]\d*$/.test(params.get('conversation')) ? params.get('conversation') : null
  const [page, setPage] = useState(0)
  const history = useLoad('/conversations?repository_id=' + repo.id + '&limit=20&offset=' + page * 20)
  const [target, setTarget] = useState(null)
  const [open, setOpen] = useState(false)
  const [revision, setRevision] = useState(0)
  const navigate = useNavigate()
  const link = (conversation) => route('chat', { repo: repo.id, conversation })
  function refresh() {
    setPage(0)
    history.reload()
  }
  async function remove() {
    await api('/conversations/' + target, { method: 'DELETE' })
    if (Number(id) === target) navigate(link(), { replace: true })
    notify('Conversation deleted')
    refresh()
  }
  return (
    <div className="ws-panel ws-tool ws-conversations">
      <aside className={'ws-history' + (open ? ' expanded' : '')}>
        <div className="ws-row">
          <Link
            className="ws-btn"
            to={link()}
            onClick={() => {
              setOpen(false)
              setRevision((r) => r + 1)
            }}
          >
            <Plus />
            New chat
          </Link>
          <button
            className="ws-round ws-mobile"
            type="button"
            aria-label="History"
            aria-expanded={open}
            onClick={() => setOpen(!open)}
          >
            {open ? <X /> : <History />}
          </button>
        </div>
        <div className="ws-history-list">
          <h3>Chat history</h3>
          <ErrorBox {...history} />
          {history.loading ? <Skeleton /> : history.data?.length === 0 && <p>No conversations yet.</p>}
          {history.data?.map((c) => (
            <div className={'ws-history-row' + (c.id === Number(id) ? ' selected' : '')} key={c.id}>
              <Link to={link(c.id)} onClick={() => setOpen(false)} title={c.title}>
                <MessageCircle />
                <span className="ws-truncate">{c.title}</span>
              </Link>
              <button
                type="button"
                className="ws-round"
                aria-label="Delete conversation"
                onClick={() => setTarget(c.id)}
              >
                <Trash2 />
              </button>
            </div>
          ))}
          <div className="ws-row">
            {page > 0 && (
              <button type="button" className="ws-link" onClick={() => setPage(page - 1)}>
                Previous
              </button>
            )}
            {history.data?.length === 20 && (
              <button type="button" className="ws-link" onClick={() => setPage(page + 1)}>
                Next
              </button>
            )}
          </div>
        </div>
      </aside>
      <Chat key={(id || 'new') + '-' + revision} id={id} refresh={refresh} />
      {target && (
        <Confirm
          title="Delete conversation?"
          description="This permanently removes the conversation and its messages."
          onConfirm={remove}
          onCancel={() => setTarget(null)}
        />
      )}
    </div>
  )
}

function Investigation() {
  const { repo, user } = useWorkspace()
  const { activeProvider } = modelPreferences(user)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState(null)
  async function submit(e) {
    e.preventDefault()
    const data = new FormData(e.currentTarget)
    const file = data.get('file')
    setBusy(true)
    setResult(null)
    setError('')
    try {
      if (file.size > 200000) throw new Error('Choose a smaller log excerpt, up to 50,000 characters.')
      const logs = file.size ? await file.text() : ''
      const description = data.get('description').trim()
      const error = data.get('error').trim()
      if (logs.length > 50000 || logs.includes('\0'))
        throw new Error('The log must be plain text, up to 50,000 characters.')
      if (!error && !description && !logs.trim())
        throw new Error('Describe the issue, paste an error or add a log file.')
      setResult(
        await api('/bugs/investigate', {
          method: 'POST',
          body: { repository_id: repo.id, error, description, logs },
        }),
      )
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="ws-two ws-bugs">
      <form className="ws-panel ws-pad ws-stack" onSubmit={submit}>
        <h2>Report a problem</h2>
        <label className="ws-field">
          Error or stack trace
          <textarea rows="7" name="error" maxLength="10000" placeholder="Paste an error message…" />
        </label>
        <label className="ws-field">
          Description
          <textarea
            rows="4"
            name="description"
            maxLength="4000"
            placeholder="What happened? What did you expect?"
          />
        </label>
        <label className="ws-field">
          <span>
            <FileUp size={16} /> Log file (optional)
          </span>
          <input type="file" name="file" accept=".log,.txt,text/plain" />
        </label>
        <small>
          Remove credentials and personal information. Logs can contain up to 50,000 characters. Analysis
          uses up to 4,000 characters from the beginning and end.{' '}
          {activeProvider &&
            'Your report, log excerpts and relevant code may be shared with ' + user.llm_model + '.'}
          {activeProvider === 'gemini' && ' ' + geminiNotice}
        </small>
        <ErrorBox error={error} />
        <button className="ws-btn primary" disabled={busy}>
          <Search />
          {busy ? 'Investigating…' : 'Investigate issue'}
        </button>
      </form>
      <section className="ws-panel ws-pad ws-stack">
        <h2>Findings</h2>
        {busy ? (
          <Loader text="Checking indexed source files" />
        ) : result ? (
          <>
            <small>Static analysis only. Possible causes and fixes have not been tested.</small>
            <Answer {...result} snippets />
          </>
        ) : (
          <Empty title="Ready to investigate" icon={Bug}>
            Describe an issue to find relevant code and plan your next debugging steps.
          </Empty>
        )}
      </section>
    </div>
  )
}
export default function Assistant({ bugs }) {
  return bugs ? <Investigation /> : <Conversations />
}
