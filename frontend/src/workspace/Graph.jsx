import { useMemo, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { Background, Controls, MarkerType, Position, ReactFlow } from '@xyflow/react'
import '@xyflow/react/dist/style.css'
import { ArrowLeftRight, ArrowUpRight, FileCode2, Network } from 'lucide-react'
import { api } from '../api'
import { Empty, ErrorBox, route, Skeleton, useLoad, useWorkspace } from './shared'
import './tools.css'

const unique = (items) => [...new Set(items.filter(Boolean))]
const group = (path) => (path.includes('/') ? path.split('/')[0] : '(root)')

function relationMap(files, modules) {
  const result = new Map()
  for (const file of files) {
    const key = modules ? group(file.path) : file.path
    if (!result.has(key)) result.set(key, { files: [], imports: new Set(), importedBy: new Set() })
    result.get(key).files.push(file)
  }
  for (const file of files) {
    const key = modules ? group(file.path) : file.path
    for (const dependency of file.dependencies) {
      if (!dependency.target) continue
      const target = modules ? group(dependency.target) : dependency.target
      if (key === target || !result.has(target)) continue
      result.get(key).imports.add(target)
      result.get(target).importedBy.add(key)
    }
  }
  return result
}
function Diagram({ path, left, right, related, select }) {
  const { theme } = useWorkspace()
  const edges = []
  const nodes = []
  const arrows = { type: MarkerType.ArrowClosed, color: '#847ade' }
  function add(id, label, group, x, y) {
    nodes.push({
      id,
      position: { x, y },
      data: {
        path: label,
        label: (
          <>
            <small>{group}</small>
            <span title={label}>{label}</span>
          </>
        ),
      },
      className: id === 'center' ? 'ws-focus-node' : '',
      sourcePosition: Position.Right,
      targetPosition: Position.Left,
    })
  }
  add('center', path, 'Selected', 0, 0)
  const inbound = left.slice(0, 7)
  const outbound = [...right.map((p) => [p, 'Imports']), ...related.map((p) => [p, 'Related'])].slice(0, 7)
  inbound.forEach((p, i) => {
    const id = 'in-' + i
    add(id, p, 'Imported by', -265, (i - (inbound.length - 1) / 2) * 92)
    edges.push({ id, source: id, target: 'center', markerEnd: arrows, style: { stroke: '#847ade' } })
  })
  outbound.forEach(([p, group], i) => {
    const id = 'out-' + i
    add(id, p, group, 265, (i - (outbound.length - 1) / 2) * 92)
    const direct = group === 'Imports'
    edges.push({
      id,
      source: 'center',
      target: id,
      markerEnd: direct ? arrows : undefined,
      style: { stroke: '#847ade', strokeDasharray: direct ? undefined : '4 5' },
    })
  })
  return (
    <div className="ws-diagram">
      <ReactFlow
        fitView
        fitViewOptions={{ padding: 0.1, maxZoom: 1.15 }}
        minZoom={0.2}
        maxZoom={1.8}
        colorMode={theme}
        nodes={nodes}
        edges={edges}
        nodesDraggable={false}
        nodesConnectable={false}
        onNodeClick={(_, node) => select(node.data.path)}
      >
        <Background gap={18} />
        <Controls showInteractive={false} />
      </ReactFlow>
      {(left.length > 7 || right.length + related.length > 7) && (
        <small className="ws-cap">
          Showing up to seven neighbors per side. All relationships are listed below.
        </small>
      )}
    </div>
  )
}
function Group({ title, values, select }) {
  if (!values?.length) return null
  return (
    <div className="ws-graph-group">
      <h3>
        {title} ({values.length})
      </h3>
      <div className="ws-tags ws-scroll">
        {values.map((v, i) =>
          select ? (
            <button key={i} type="button" onClick={() => select(v)}>
              {v}
            </button>
          ) : (
            <span key={i}>{v}</span>
          ),
        )}
      </div>
    </div>
  )
}
function Inspector({ record, modules, models, openFile }) {
  const { repo } = useWorkspace()
  if (modules)
    return <Group title="Module files" values={record.files.map((f) => f.path)} select={openFile} />
  const f = record.files[0]
  return (
    <div className="ws-stack">
      <div className="ws-actions">
        <Link className="ws-link" to={route('explorer', { repo: repo.id, path: f.path })}>
          <FileCode2 />
          Open file
          <ArrowUpRight />
        </Link>
        <Link className="ws-link" to={route('impact', { repo: repo.id, path: f.path })}>
          <ArrowLeftRight />
          Impact
        </Link>
      </div>
      <Group title="Imports" values={unique(f.dependencies.map((d) => d.name))} />
      <Group
        title="API routes"
        values={f.endpoints.map((e) => e.method + ' ' + e.path + ' → ' + e.handler)}
      />
      <Group
        title="Database models"
        values={models
          .filter((m) => m.path === f.path)
          .map((m) => [m.name, ...m.relationships].join(' → '))}
      />
      <h3>Symbols ({f.symbols.length})</h3>
      {f.symbols.map((s, i) => (
        <Link
          key={i}
          className="ws-detail-link"
          to={route('explorer', { repo: repo.id, path: f.path, start: s.start_line, end: s.end_line })}
        >
          {s.parent && s.parent + '.'}
          {s.name}
          <small>
            {s.kind} · L{s.start_line}–{s.end_line}
          </small>
          {s.calls?.length > 0 && <small>Calls {s.calls.join(', ')}</small>}
        </Link>
      ))}
    </div>
  )
}
export default function Graph({ impact }) {
  const { repo } = useWorkspace()
  const [params, setParams] = useSearchParams()
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [result, setResult] = useState(null)
  const index = useLoad('/repositories/' + repo.id + '/architecture', repo.sha)
  const modules = !impact && params.get('view') === 'modules'
  const map = useMemo(() => relationMap(index.data?.files || [], modules), [index.data, modules])
  if (index.loading) return <Skeleton />
  if (index.error) return <ErrorBox {...index} />
  if (!map.size) return <Empty title="No files to analyze" />
  const files = [...map.keys()]
  const path = map.has(params.get('path')) ? params.get('path') : files[0]
  const record = map.get(path)
  const symbols = unique(record.files[0].symbols.map((s) => s.name))
  const symbol = symbols.includes(params.get('symbol')) ? params.get('symbol') : ''
  const target = JSON.stringify([path, symbol, repo.sha])
  const analysis = result?.target === target ? result.data : null
  const left = analysis?.imported_by || [...record.importedBy]
  const right = analysis?.direct || [...record.imports]
  const related = unique([...(analysis?.tests || []), ...(analysis?.related || [])]).filter(
    (p) => !right.includes(p) && !left.includes(p) && p !== path,
  )
  function select(path, asModule = modules, symbol = '') {
    setError('')
    setParams({
      repo: repo.id,
      path,
      ...(asModule ? { view: 'modules' } : {}),
      ...(symbol ? { symbol } : {}),
    })
  }
  async function analyze() {
    setBusy(true)
    setError('')
    try {
      const data = await api('/impact/analyze', {
        method: 'POST',
        body: { repository_id: repo.id, path, symbol: symbol || undefined },
      })
      setResult({ target, data })
    } catch (err) {
      setError(err.message)
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="ws-stack">
      <div className="ws-actions ws-graph-tools">
        {!impact && (
          <div className="ws-tabs">
            <button
              type="button"
              aria-pressed={!modules}
              onClick={() => select(record.files[0].path, false)}
            >
              <FileCode2 />
              Files
            </button>
            <button
              type="button"
              aria-pressed={modules}
              onClick={() => select(group(record.files[0].path), true)}
            >
              <Network />
              Modules
            </button>
          </div>
        )}
        <select
          aria-label={modules ? 'Module' : 'File'}
          value={path}
          onChange={(e) => select(e.target.value)}
          disabled={busy}
        >
          {files.map((f) => (
            <option key={f}>{f}</option>
          ))}
        </select>
        {impact && (
          <>
            <select
              aria-label="Symbol"
              disabled={busy}
              value={symbol}
              onChange={(e) => select(path, false, e.target.value)}
            >
              <option value="">Entire file</option>
              {symbols.map((s) => (
                <option key={s}>{s}</option>
              ))}
            </select>
            <button className="ws-btn primary" type="button" disabled={busy} onClick={analyze}>
              <ArrowLeftRight />
              {busy ? 'Analyzing…' : 'Analyze impact'}
            </button>
          </>
        )}
      </div>
      <ErrorBox error={error} />
      {analysis && (
        <div className="ws-panel ws-pad ws-stack">
          <h2>Potential impact</h2>
          <div>{analysis.summary}</div>
          {analysis.limitations.map((text, i) => (
            <small key={i}>{text}</small>
          ))}
        </div>
      )}
      <div className="ws-panel ws-graph">
        <Diagram
          key={target + Boolean(analysis) + modules}
          path={path}
          left={left}
          right={right}
          related={related}
          select={select}
        />
        <aside className="ws-stack">
          <h3>{path}</h3>
          <Inspector
            models={index.data.overview?.models || []}
            modules={modules}
            record={record}
            openFile={(p) => select(p, false)}
          />
        </aside>
      </div>
      <section className="ws-panel ws-pad ws-stack">
        <h2>Relationships</h2>
        <small>
          Arrows point from importer to dependency. Dashed links indicate possible relationships. Click a
          node to inspect it. Dynamic imports and unsupported syntax may be missing.
        </small>
        {!left.length && !right.length && <p>No resolved project imports for this selection.</p>}
        <Group title="Imported by" values={left} select={select} />
        <Group title="Direct dependencies" values={right} select={select} />
        {analysis && (
          <>
            <Group title="Related files" values={analysis.related} select={select} />
            <Group title="Potentially affected tests" values={analysis.tests} select={select} />
            <Group title="Related functions" values={analysis.functions} />
            <Group
              title="Connected API routes"
              values={analysis.endpoints.map(
                (ep) => ep.method + ' ' + ep.path + ' · ' + ep.file + ':' + ep.line,
              )}
            />
            <Group title="Related database models" values={analysis.models} />
          </>
        )}
        {!impact && (
          <Group
            title="Repository endpoints"
            values={index.data.files.flatMap((f) =>
              f.endpoints.map((e) => e.method + ' ' + e.path + ' · ' + f.path + ':' + e.line),
            )}
          />
        )}
      </section>
    </div>
  )
}
