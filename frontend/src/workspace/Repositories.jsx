import { useState } from 'react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import {
  Activity,
  Archive,
  ArrowRight,
  ArrowUpRight,
  Box,
  Braces,
  Bug,
  ChevronRight,
  CircleCheck,
  CodeXml,
  Files,
  FolderGit2,
  GitBranch,
  Github,
  MessageCircle,
  Network,
  Plus,
  RefreshCw,
  Trash2,
  Upload,
} from 'lucide-react'
import { api, upload } from '../api'
import { geminiNotice, modelPreferences } from './model'
import {
  ago,
  Confirm,
  Empty,
  ErrorBox,
  fmt,
  Loader,
  processing,
  route,
  SearchBox,
  Skeleton,
  useLoad,
  useWorkspace,
} from './shared'
import RepositoryArt from './RepositoryArt'

const methods = [
  ['github', 'GitHub', Github],
  ['zip', 'Upload ZIP', Archive],
]
const quick = [
  ['chat', 'Ask a question', MessageCircle],
  ['explorer', 'Explore files', CodeXml],
  ['architecture', 'View architecture', Network],
  ['bugs', 'Investigate a bug', Bug],
]
function Status({ item }) {
  return (
    <span className={'ws-status ' + item.status}>
      <i />
      {item.status}
      {processing(item) && ' · ' + item.progress + '%'}
    </span>
  )
}
function RepoIdentity({ item: r }) {
  const Icon = r.source === 'github' ? Github : Archive
  return (
    <>
      <span className="ws-icon">
        <Icon />
      </span>
      <div className="ws-grow">
        <strong className="ws-truncate">{r.name}</strong>
        <small className="ws-truncate">
          {[r.owner, r.branch || 'ZIP archive'].filter(Boolean).join(' / ')}
        </small>
      </div>
    </>
  )
}
const byRecent = (a, b) => new Date(b.indexed_at || b.created_at) - new Date(a.indexed_at || a.created_at)

export function Dashboard() {
  const { repos, repo, firstName } = useWorkspace()
  const recent = [...repos].sort(byRecent).slice(0, 4)
  const chats = useLoad('/conversations?limit=4')
  const count = useLoad('/conversations/count')
  const metrics = [
    [FolderGit2, 'Repositories', repos.length],
    [Files, 'Indexed files', repos.reduce((n, r) => n + r.file_count, 0)],
    [MessageCircle, 'Conversations', count.data?.count],
  ]
  return (
    <div className="ws-stack">
      <section className="ws-hero">
        <div>
          <h2>
            Welcome{repo ? ' back' : ''}, {firstName}!
          </h2>
          <p>
            {repo
              ? 'Pick up where you left off or connect another codebase.'
              : 'Connect a repository to explore its architecture and ask questions about the code.'}
          </p>
          <div className="ws-actions">
            {repo ? (
              <Link to={route('chat', { repo: repo.id })} className="ws-btn primary">
                <MessageCircle />
                Open assistant
              </Link>
            ) : (
              <Link to={route('connect')} className="ws-btn primary">
                <Github />
                Connect GitHub
              </Link>
            )}
            <Link className="ws-btn" to={route('connect', { method: 'zip' })}>
              <Upload />
              Upload ZIP
            </Link>
          </div>
        </div>
        <RepositoryArt />
      </section>
      <section aria-label="Workspace totals" className="ws-metrics">
        {metrics.map(([Icon, label, total]) => (
          <div className="ws-panel" key={label}>
            <span className="ws-icon">
              <Icon />
            </span>
            <div>
              <span>{label}</span>
              <strong>{total === undefined ? '–' : fmt(total)}</strong>
            </div>
          </div>
        ))}
      </section>
      <ErrorBox {...count} />
      {repo && (
        <div className="ws-quick">
          {quick.map(([path, label, Icon]) => (
            <Link key={path} to={route(path, { repo: repo.id })}>
              <Icon />
              {label}
              <ArrowUpRight />
            </Link>
          ))}
        </div>
      )}
      <div className="ws-two">
        <section className="ws-panel">
          <div className="ws-title">
            <h2>Recent repositories</h2>
            <Link className="ws-link" to={route('repositories')}>
              View all <ArrowRight />
            </Link>
          </div>
          {recent.length ? (
            recent.map((r) => (
              <Link className="ws-item" key={r.id} to={route('repositories/' + r.id)}>
                <RepoIdentity item={r} />
                <Status item={r} />
                <ChevronRight />
              </Link>
            ))
          ) : (
            <Empty title="No repositories yet">Connected projects will appear here.</Empty>
          )}
        </section>
        <section className="ws-panel">
          <div className="ws-title">
            <h2>Recent conversations</h2>
            {repo && (
              <Link className="ws-link" to={route('chat', { repo: repo.id })}>
                New chat <Plus />
              </Link>
            )}
          </div>
          <ErrorBox {...chats} />
          {chats.loading ? (
            <Skeleton />
          ) : chats.data?.length ? (
            chats.data.map((c) => (
              <Link
                className="ws-item"
                key={c.id}
                to={route('chat', { repo: c.repository_id, conversation: c.id })}
              >
                <span className="ws-icon">
                  <MessageCircle />
                </span>
                <div className="ws-grow">
                  <strong className="ws-truncate">{c.title}</strong>
                  <small>
                    {repos.find((r) => r.id === c.repository_id)?.name} · {ago(c.updated_at)}
                  </small>
                </div>
                <ChevronRight />
              </Link>
            ))
          ) : (
            !chats.error && (
              <Empty icon={MessageCircle} title="No conversations yet">
                Ask your first question in the code assistant.
              </Empty>
            )
          )}
        </section>
      </div>
      <section className="ws-panel">
        <div className="ws-title">
          <h2>Indexing activity</h2>
          <Activity />
        </div>
        {repos.length ? (
          [...repos]
            .sort((a, b) => Number(processing(b)) - Number(processing(a)) || byRecent(a, b))
            .slice(0, 4)
            .map((r) => (
              <Link key={r.id} className="ws-item" to={route('repositories/' + r.id)}>
                <Status item={r} />
                <strong className="ws-grow ws-truncate">{r.name}</strong>
                {processing(r) ? (
                  <progress max="100" value={r.progress} />
                ) : (
                  <small>
                    {fmt(r.file_count)} files · {ago(r.indexed_at || r.created_at)}
                  </small>
                )}
              </Link>
            ))
        ) : (
          <div className="ws-pad ws-muted">Indexing starts automatically when you add a project.</div>
        )}
      </section>
    </div>
  )
}

export function Repositories() {
  const { repos } = useWorkspace()
  const [search, setSearch] = useState('')
  const [status, setStatus] = useState('')
  const [language, setLanguage] = useState('')
  const [order, setOrder] = useState('recent')
  const [shown, setShown] = useState(12)
  const results = repos.filter(
    (r) =>
      (!status || status === r.status) &&
      (!language || language === r.language) &&
      [r.name, r.owner, r.language, ...r.frameworks]
        .join(' ')
        .toLowerCase()
        .includes(search.trim().toLowerCase()),
  )
  results.sort(
    order === 'name'
      ? (a, b) => a.name.localeCompare(b.name)
      : order === 'files'
        ? (a, b) => b.file_count - a.file_count
        : byRecent,
  )
  if (!repos.length)
    return (
      <div className="ws-panel">
        <Empty
          title="Your repositories"
          action={
            <Link className="ws-btn primary" to={route('connect')}>
              <Plus />
              Add your first repository
            </Link>
          }
        >
          Import a GitHub branch or a ZIP archive to start exploring your code.
        </Empty>
      </div>
    )
  return (
    <div className="ws-stack">
      <div className="ws-actions ws-filters">
        <SearchBox placeholder="Find a repository" value={search} onChange={setSearch} />
        <select aria-label="Status" value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All statuses</option>
          {['queued', 'indexing', 'ready', 'failed'].map((s) => (
            <option key={s}>{s}</option>
          ))}
        </select>
        <select aria-label="Language" value={language} onChange={(e) => setLanguage(e.target.value)}>
          <option value="">All languages</option>
          {[...new Set(repos.map((r) => r.language).filter(Boolean))].sort().map((l) => (
            <option key={l}>{l}</option>
          ))}
        </select>
        <select aria-label="Sort" value={order} onChange={(e) => setOrder(e.target.value)}>
          <option value="recent">Most recent</option>
          <option value="name">Name</option>
          <option value="files">Most files</option>
        </select>
      </div>
      {!results.length && <Empty title="No matching repositories">Try a different search or filter.</Empty>}
      <div className="ws-cards">
        {results.slice(0, shown).map((r) => (
          <Link className="ws-panel ws-repo-card" key={r.id} to={route('repositories/' + r.id)}>
            <div className="ws-actions">
              <RepoIdentity item={r} />
              <ArrowUpRight />
            </div>
            <div className="ws-tags">
              {[r.language, ...r.frameworks].filter(Boolean).map((tag) => (
                <span key={tag}>{tag}</span>
              ))}
            </div>
            <div className="ws-actions ws-counts">
              <span>
                <Files />
                {fmt(r.file_count)} files
              </span>
              <span>
                <Braces />
                {fmt(r.function_count)} functions
              </span>
              <span>
                <Box />
                {fmt(r.class_count)} classes
              </span>
            </div>
            <div className="ws-row">
              <Status item={r} />
              <small>Indexed {ago(r.indexed_at).toLowerCase()}</small>
            </div>
          </Link>
        ))}
      </div>
      {results.length > shown && (
        <button className="ws-btn" onClick={() => setShown(shown + 12)}>
          Show more
        </button>
      )}
    </div>
  )
}

export function RepositoryDetails() {
  const { repo, refresh, update, notify } = useWorkspace()
  const [busy, setBusy] = useState(false)
  const [confirm, setConfirm] = useState(false)
  const navigate = useNavigate()
  const info = repo.overview || {}
  const resource = '/repositories/' + repo.id
  async function reindex() {
    setBusy(true)
    try {
      await api(resource + '/index', { method: 'POST' })
      notify('Indexing requested')
      refresh()
    } catch (e) {
      notify(e.message, true)
    } finally {
      setBusy(false)
    }
  }
  async function remove() {
    await api(resource, { method: 'DELETE' })
    navigate(route('repositories'), { replace: true })
    update((items) => items.filter((r) => r.id !== repo.id))
    notify('Repository deleted')
    refresh()
  }
  return (
    <div className="ws-stack">
      <Link className="ws-link" to={route('repositories')}>
        ← All repositories
      </Link>
      <section className="ws-panel ws-pad ws-stack">
        <div className="ws-actions">
          <RepoIdentity item={repo} />
          <Status item={repo} />
          <button type="button" className="ws-btn" onClick={reindex} disabled={busy || processing(repo)}>
            <RefreshCw />
            Reindex
          </button>
          <button type="button" className="ws-btn danger" onClick={() => setConfirm(true)}>
            <Trash2 />
            Delete
          </button>
        </div>
        {processing(repo) && <progress value={repo.progress} max="100" />}
        <ErrorBox error={repo.error} />
        {repo.sha && (
          <div className="ws-muted">
            Last indexed {ago(repo.indexed_at).toLowerCase()} · {repo.branch || 'ZIP snapshot'} ·{' '}
            <code title={repo.sha}>{repo.sha.slice(0, 12)}</code>
          </div>
        )}
        <div className="ws-tags">
          {[repo.language, ...repo.frameworks].filter(Boolean).map((t) => (
            <span key={t}>{t}</span>
          ))}
        </div>
        <div className="ws-actions ws-counts">
          <span>
            <Files />
            {fmt(repo.file_count)} files
          </span>
          <span>
            <Braces />
            {fmt(repo.function_count)} functions
          </span>
          <span>
            <Box />
            {fmt(repo.class_count)} classes
          </span>
        </div>
        {repo.status === 'ready' && (
          <div className="ws-actions">
            {quick.map(([path, label, Icon], i) => (
              <Link
                key={path}
                className={'ws-btn' + (i ? '' : ' primary')}
                to={route(path, { repo: repo.id })}
              >
                <Icon />
                {label}
              </Link>
            ))}
          </div>
        )}
      </section>
      {info.stats && (
        <section className="ws-panel ws-pad ws-stack">
          <h2>Latest index</h2>
          <div className="ws-tags">
            {Object.entries(info.stats).map(([key, n]) => (
              <span key={key}>
                {fmt(n)} {key}
              </span>
            ))}
          </div>
          {info.warnings?.map((warning, i) => (
            <p key={i}>{warning}</p>
          ))}
        </section>
      )}
      {repo.status === 'ready' && (
        <div className="ws-two">
          {[
            ['Languages', Object.entries(info.languages || {}).map(([lang, n]) => lang + ' · ' + n)],
            ['Top-level modules', info.modules],
            ['Entry points', info.entry_points, true],
            ['Configuration', info.configs, true],
            ['Dependencies', info.dependencies],
            ['Database models', info.models?.map((m) => m.name)],
          ].map(([title, values, files]) => (
            <section className="ws-panel ws-pad ws-stack" key={title}>
              <h3>{title}</h3>
              <div className="ws-tags ws-scroll">
                {values?.length
                  ? values.map((v, i) =>
                      files ? (
                        <Link key={i} to={route('explorer', { repo: repo.id, path: v })}>
                          {v}
                        </Link>
                      ) : (
                        <span key={i}>{v}</span>
                      ),
                    )
                  : 'None detected'}
              </div>
            </section>
          ))}
        </div>
      )}
      {confirm && (
        <Confirm
          title={'Delete ' + repo.name + '?'}
          description="The project, index and its conversations will be permanently removed from CodeMind."
          onConfirm={remove}
          onCancel={() => setConfirm(false)}
        />
      )}
    </div>
  )
}

export function Connect() {
  const { user, refresh, update, notify } = useWorkspace()
  const { activeProvider } = modelPreferences(user)
  const navigate = useNavigate()
  const [params] = useSearchParams()
  const [method, setMethod] = useState(() => (params.get('method') === 'zip' ? 'zip' : 'github'))
  const [url, setUrl] = useState('')
  const [preview, setPreview] = useState(null)
  const [branch, setBranch] = useState('')
  const [file, setFile] = useState(null)
  const [exclusions, setExclusions] = useState('')
  const [progress, setProgress] = useState(0)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const github = method === 'github'
  const max = user.max_upload_mb || 20

  function selectFile(f) {
    const problem = f && (!/\.zip$/i.test(f.name) || !f.size || f.size > max * 1024 * 1024)
    setFile(problem ? null : f)
    setError(problem ? 'Select a non-empty .zip file up to ' + max + ' MB.' : '')
  }
  async function submit(e) {
    e.preventDefault()
    setError('')
    setBusy(true)
    try {
      let item
      if (github) {
        if (!/^https:\/\/github\.com\/[\w-]+\/[\w.-]+\/?$/i.test(url.trim()))
          throw new Error('Use a GitHub repository URL with an owner and repository name.')
        if (!preview) {
          const project = await api('/repositories/preview', { method: 'POST', body: { url: url.trim() } })
          setPreview(project)
          setBranch(project.default_branch)
          return
        }
        item = await api('/repositories/connect', {
          method: 'POST',
          body: {
            url: url.trim(),
            branch,
            exclusions: exclusions
              .split('\n')
              .map((s) => s.trim())
              .filter(Boolean),
          },
        })
      } else {
        if (!file) throw new Error('Select a ZIP file to upload.')
        const data = new FormData()
        data.append('file', file)
        data.append('exclusions', exclusions)
        setProgress(0)
        item = await upload('/repositories/upload', data, setProgress)
      }
      update((items) => [item, ...items.filter((r) => r.id !== item.id)])
      refresh()
      navigate(route('repositories/' + item.id))
      notify('Repository connected')
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <section className="ws-panel ws-pad ws-connect ws-stack">
      <div>
        <h2>Bring your code into CodeMind</h2>
        <p>Choose a project to index. Only connect code you have permission to share.</p>
      </div>
      <div className="ws-tabs">
        {methods.map(([id, label, Icon]) => (
          <button
            type="button"
            key={id}
            disabled={busy}
            aria-pressed={method === id}
            onClick={() => {
              setMethod(id)
              setError('')
            }}
          >
            <Icon />
            {label}
          </button>
        ))}
      </div>
      <form onSubmit={submit} className="ws-stack">
        {github ? (
          <>
            <label className="ws-field">
              Repository URL
              <input
                type="url"
                placeholder="https://github.com/owner/repository"
                required
                disabled={busy}
                value={url}
                onChange={(e) => {
                  setUrl(e.target.value)
                  setPreview(null)
                  setError('')
                }}
              />
            </label>
            <div className="ws-muted">
              {user.github_login ? (
                'Connected as @' + user.github_login
              ) : user.github_enabled ? (
                <>
                  <Link className="ws-link" to={route('settings')}>
                    Link your GitHub account
                  </Link>{' '}
                  to access private repositories.
                </>
              ) : (
                'Use a public repository. Private access requires GitHub OAuth on this server.'
              )}
            </div>
            {preview && (
              <div className="ws-panel ws-pad ws-stack">
                <div>
                  <strong>
                    {preview.owner} / {preview.name}
                  </strong>{' '}
                  · {preview.private ? 'Private' : 'Public'}
                  {preview.description && <p>{preview.description}</p>}
                </div>
                <label className="ws-field">
                  <span>
                    <GitBranch size={14} /> Branch
                  </span>
                  <select
                    value={branch}
                    required
                    disabled={busy}
                    onChange={(e) => setBranch(e.target.value)}
                  >
                    {[...new Set([preview.default_branch, ...preview.branches])].map((b) => (
                      <option key={b}>{b}</option>
                    ))}
                  </select>
                </label>
              </div>
            )}
          </>
        ) : (
          <>
            <label
              className="ws-drop"
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault()
                if (!busy) selectFile(e.dataTransfer.files[0])
              }}
            >
              <input
                type="file"
                accept=".zip,application/zip"
                aria-label="Choose ZIP file"
                disabled={busy}
                onChange={(e) => selectFile(e.target.files[0])}
              />
              {file ? <CircleCheck /> : <Upload />}
              <strong>{file ? file.name : 'Drop a ZIP here or browse files'}</strong>
              <small>
                {file ? (file.size / 1024 / 1024).toFixed(2) + ' MB' : 'Maximum ' + max + ' MB'}
              </small>
            </label>
            {busy && (
              <div>
                Uploaded {progress}%<progress max="100" value={progress} />
              </div>
            )}
          </>
        )}
        {(!github || preview) && (
          <details>
            <summary>Exclude files and folders</summary>
            <label className="ws-field">
              Additional patterns, one per line
              <textarea
                rows="3"
                value={exclusions}
                onChange={(e) => setExclusions(e.target.value)}
                placeholder={'docs/*\n*.generated.js'}
              />
            </label>
          </details>
        )}
        <small>
          Remove secrets before importing. The server retains source files and original ZIPs, including
          excluded files, until you delete the repository.{' '}
          {activeProvider === 'model' && 'Relevant code and questions may be sent to the configured AI provider.'}
          {activeProvider === 'gemini' && 'Relevant code and questions may be sent to Gemini. ' + geminiNotice}
        </small>
        <ErrorBox error={error} />
        {busy ? (
          <Loader text={!github ? 'Uploading' : preview ? 'Connecting' : 'Fetching details'} />
        ) : (
          <button className="ws-btn primary" disabled={!github && !file}>
            {!github ? 'Upload and index' : preview ? 'Connect and index' : 'Preview repository'}
            <ArrowRight />
          </button>
        )}
      </form>
    </section>
  )
}
