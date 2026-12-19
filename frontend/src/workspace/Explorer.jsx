import { useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import {
  ArrowLeftRight,
  ChevronDown,
  ChevronRight,
  FileCode2,
  Folder,
  FolderOpen,
  Sparkles,
  WrapText,
} from 'lucide-react'
import { api } from '../api'
import {
  CopyButton,
  Empty,
  ErrorBox,
  Loader,
  route,
  SearchBox,
  Skeleton,
  useLoad,
  useWorkspace,
} from './shared'
import { Answer, Source } from './Code'
import './tools.css'

function createTree(files) {
  const root = { folders: new Map(), files: [] }
  for (const item of files) {
    const parts = item.path.split('/')
    const name = parts.pop()
    let directory = root
    for (const key of parts) {
      if (!directory.folders.has(key)) directory.folders.set(key, { folders: new Map(), files: [] })
      directory = directory.folders.get(key)
    }
    directory.files.push({ ...item, name })
  }
  return root
}
function Tree({ dir, prefix = '', selected, search, select }) {
  const [expanded, setExpanded] = useState({})
  return (
    <>
      {[...dir.folders]
        .sort(([a], [b]) => a.localeCompare(b))
        .map(([name, child]) => {
          const path = prefix + name + '/'
          const open = expanded[path] ?? (Boolean(search) || selected?.startsWith(path) || false)
          return (
            <div key={path}>
              <button
                type="button"
                aria-expanded={open}
                onClick={() => setExpanded({ ...expanded, [path]: !open })}
              >
                {open ? (
                  <>
                    <ChevronDown />
                    <FolderOpen />
                  </>
                ) : (
                  <>
                    <ChevronRight />
                    <Folder />
                  </>
                )}
                {name}
              </button>
              {open && (
                <div className="ws-branch">
                  <Tree dir={child} prefix={path} search={search} selected={selected} select={select} />
                </div>
              )}
            </div>
          )
        })}
      {dir.files.map((f) => (
        <button
          type="button"
          key={f.path}
          title={f.path}
          aria-pressed={selected === f.path}
          onClick={() => select(f.path)}
        >
          <FileCode2 />
          {f.name}
        </button>
      ))}
    </>
  )
}

function FileDetails({ file, select }) {
  const { repo } = useWorkspace()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [response, setResponse] = useState(null)
  async function explain() {
    setBusy(true)
    setError('')
    try {
      setResponse(
        await api('/chat', {
          method: 'POST',
          body: {
            repository_id: repo.id,
            question: 'Explain the purpose, main symbols and dependencies of ' + file.path + '.',
            filters: { path: file.path },
          },
        }),
      )
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }
  const related = [
    ...new Set(
      file.dependencies
        .map((d) => d.target)
        .filter(Boolean)
        .concat(file.imported_by),
    ),
  ]
  return (
    <aside className="ws-details">
      <h3>File insights</h3>
      {!response && (
        <button className="ws-btn" disabled={busy} onClick={explain}>
          <Sparkles />
          {busy ? 'Searching…' : 'Explain this file'}
        </button>
      )}
      <ErrorBox error={error} />
      {response && (
        <>
          <Answer {...response} />
          <Link
            className="ws-link"
            to={route('chat', { repo: repo.id, conversation: response.conversation_id })}
          >
            Continue in assistant
          </Link>
        </>
      )}
      <Link to={route('impact', { repo: repo.id, path: file.path })} className="ws-link">
        <ArrowLeftRight />
        Analyze impact
      </Link>
      <h3>Symbols ({file.symbols.length})</h3>
      {file.symbols.map((symbol, i) => (
        <button
          key={i}
          type="button"
          className="ws-detail-link"
          onClick={() => select(file.path, symbol.start_line, symbol.end_line)}
        >
          {symbol.parent && symbol.parent + '.'}
          {symbol.name}
          <small>
            {symbol.kind} · L{symbol.start_line}
          </small>
        </button>
      ))}
      <h3>Endpoints ({file.endpoints.length})</h3>
      {file.endpoints.map((ep, i) => (
        <button key={i} type="button" className="ws-detail-link" onClick={() => select(file.path, ep.line)}>
          {ep.method} {ep.path}
          <small>{ep.handler}</small>
        </button>
      ))}
      <h3>Dependencies ({file.dependencies.length})</h3>
      {file.dependencies.map((d, i) =>
        d.target ? (
          <button key={i} type="button" className="ws-detail-link" onClick={() => select(d.target)}>
            {d.name}
          </button>
        ) : (
          <small key={i}>{d.name}</small>
        ),
      )}
      <h3>Related files ({related.length})</h3>
      {related.map((p) => (
        <button key={p} type="button" className="ws-detail-link" onClick={() => select(p)}>
          {p}
        </button>
      ))}
    </aside>
  )
}

export default function Explorer() {
  const { repo } = useWorkspace()
  const [params, setParams] = useSearchParams()
  const [search, setSearch] = useState('')
  const [wrap, setWrap] = useState(false)
  const url = '/repositories/' + repo.id + '/files'
  const files = useLoad(url, repo.sha)
  const path = params.get('path') || files.data?.[0]?.path
  const sha = params.get('sha') || repo.sha
  const start = Number(params.get('start')) || undefined
  const end = Number(params.get('end')) || undefined
  const content = useLoad(path ? url + '/content?' + new URLSearchParams({ path, sha }) : null)
  function select(path, start, end) {
    const params = { repo: repo.id, path }
    if (start) {
      params.start = start
      params.end = end || start
    }
    setParams(params)
  }
  const filtered = useMemo(
    () => files.data?.filter((f) => f.path.toLowerCase().includes(search.toLowerCase())) || [],
    [files.data, search],
  )
  const tree = useMemo(() => createTree(filtered), [filtered])
  if (files.error) return <ErrorBox {...files} />
  if (files.loading) return <Skeleton />
  return (
    <section className="ws-panel ws-tool ws-explorer">
      <aside className="ws-tree">
        <SearchBox value={search} onChange={setSearch} placeholder="Find a file" />
        <div>
          <Tree key={search + ':' + path} dir={tree} search={search} selected={path} select={select} />
        </div>
        {!filtered.length && <p>No matching files</p>}
      </aside>
      {content.loading ? (
        <Loader text="Loading source" />
      ) : content.error ? (
        <div className="ws-pad">
          <ErrorBox {...content} />
          {sha !== repo.sha && (
            <button type="button" className="ws-btn" onClick={() => select(path)}>
              Open latest file
            </button>
          )}
        </div>
      ) : !content.data ? (
        <Empty title="Select a file" />
      ) : (
        <>
          <div className="ws-file">
            <div className="ws-file-bar">
              <strong className="ws-grow" title={path}>
                {path}
              </strong>
              <button
                type="button"
                className="ws-round"
                title="Wrap lines"
                aria-label="Wrap lines"
                aria-pressed={wrap}
                onClick={() => setWrap(!wrap)}
              >
                <WrapText />
              </button>
              <CopyButton value={content.data.content} />
            </div>
            <Source
              code={content.data.content}
              path={path}
              language={content.data.language}
              start={start}
              end={end}
              wrap={wrap}
            />
          </div>
          <FileDetails key={path} file={content.data} select={select} />
        </>
      )}
    </section>
  )
}
