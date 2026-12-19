import { lazy, Suspense, useCallback, useEffect, useState } from 'react'
import {
  Link,
  Navigate,
  NavLink,
  Route,
  Routes,
  useLocation,
  useNavigate,
  useSearchParams,
} from 'react-router-dom'
import {
  ArrowLeftRight,
  Bug,
  CheckCircle2,
  ChevronDown,
  CircleAlert,
  CodeXml,
  FolderGit2,
  LayoutGrid,
  LogOut,
  Menu,
  MessageSquareCode,
  Moon,
  Network,
  Plus,
  Settings as Gear,
  Sun,
  X,
} from 'lucide-react'
import Logo from '../Logo'
import { ErrorBox, processing, RepoGate, route, Session, Skeleton, useLoad } from './shared'
import { Dashboard, Connect, Repositories, RepositoryDetails } from './Repositories'
import Settings from './Settings'
import './workspace.css'

const Assistant = lazy(() => import('./Assistant'))
const Explorer = lazy(() => import('./Explorer'))
const Graph = lazy(() => import('./Graph'))

const tools = [
  ['chat', 'Code assistant', MessageSquareCode],
  ['explorer', 'Code explorer', CodeXml],
  ['bugs', 'Bug investigation', Bug],
  ['architecture', 'Architecture', Network],
  ['impact', 'Change impact', ArrowLeftRight],
]
const navigation = [
  [
    'Workspace',
    [
      ['', 'Dashboard', LayoutGrid],
      ['repositories', 'Repositories', FolderGit2],
    ],
  ],
  ['Intelligence', tools],
]
const labels = Object.fromEntries(
  navigation.flatMap(([, items]) => items.map(([id, title]) => [id, title])),
)
const tabTitle = (tab) =>
  labels[tab] || { settings: 'Settings', connect: 'Connect repository' }[tab] || 'Workspace'

export default function Workspace({ user, setUser, logout, theme, setTheme }) {
  const [params] = useSearchParams()
  const { pathname } = useLocation()
  const [, , tab = '', detailId] = pathname.split('/')
  const scoped = tools.some(([name]) => name === tab)
  const navigate = useNavigate()
  const { data: repos = [], loading, error, reload, update } = useLoad('/repositories')
  const [selected, setSelected] = useState(null)
  const [drawer, setDrawer] = useState(false)
  const [toast, setToast] = useState(null)
  const notify = useCallback((text, failed = false) => setToast({ text, failed }), [])
  async function signOut() {
    try {
      await logout()
    } catch (error) {
      notify(error.message, true)
    }
  }
  const requested = detailId || params.get('repo')
  const repo =
    repos.find((r) => r.id === Number(requested || selected)) ||
    repos.find((r) => r.status === 'ready') ||
    repos[0]
  const missing = requested && repo?.id !== Number(requested)
  const running = repos.some(processing)

  useEffect(() => {
    if (running) {
      const timer = setInterval(reload, 2500)
      return () => clearInterval(timer)
    }
  }, [running, reload])
  useEffect(() => {
    if (scoped && repo && !missing) setSelected(repo.id)
  }, [repo?.id, missing, scoped])
  useEffect(() => {
    if (toast) {
      const timer = setTimeout(() => setToast(null), 4200)
      return () => clearTimeout(timer)
    }
  }, [toast])
  useEffect(() => {
    setDrawer(false)
  }, [pathname])
  useEffect(() => {
    function close(e) {
      if (e.key === 'Escape') setDrawer(false)
    }
    if (drawer) window.addEventListener('keydown', close)
    return () => window.removeEventListener('keydown', close)
  }, [drawer])

  const firstName = user.name.trim().split(/\s+/)[0]
  const initials = user.name
    .trim()
    .split(/\s+/)
    .slice(0, 2)
    .map((w) => w[0])
    .join('')
    .toUpperCase()
  const navLink = ([id, title, Icon]) => (
    <NavLink
      key={id}
      end={!id}
      onClick={() => setDrawer(false)}
      className="ws-nav-link"
      to={route(id, tools.some(([name]) => name === id) ? { repo: repo?.id } : {})}
    >
      <Icon />
      {title}
    </NavLink>
  )
  const context = {
    user,
    setUser,
    logout,
    theme,
    setTheme,
    repos,
    repo,
    refresh: reload,
    update,
    notify,
    firstName,
    initials,
  }

  return (
    <Session.Provider value={context}>
      <div className={'workspace' + (drawer ? ' drawer-open' : '')}>
        {drawer && (
          <button
            type="button"
            aria-label="Close backdrop"
            className="ws-backdrop"
            onClick={() => setDrawer(false)}
          />
        )}
        <aside className="ws-sidebar">
          <div className="ws-brand">
            <Link to="/">
              <Logo inverse />
            </Link>
            <button
              type="button"
              aria-label="Close menu"
              className="ws-mobile ws-round"
              onClick={() => setDrawer(false)}
            >
              <X />
            </button>
          </div>
          <nav aria-label="Main">
            {navigation.map(([label, items]) => (
              <div key={label}>
                <div className="ws-nav-label">{label}</div>
                {items.map(navLink)}
              </div>
            ))}
          </nav>
          <div className="ws-sidebar-bottom">
            {navLink(['settings', 'Settings', Gear])}
            <div className="ws-account">
              <Link className="ws-account-link" to={route('settings')}>
                <span className="ws-avatar">{initials}</span>
                <span className="ws-truncate">
                  {user.name}
                  <small className="ws-truncate">{user.email}</small>
                </span>
              </Link>
              <button
                type="button"
                title="Log out"
                aria-label="Log out"
                className="ws-round"
                onClick={signOut}
              >
                <LogOut />
              </button>
            </div>
          </div>
        </aside>
        <div className="ws-body">
          <header className="ws-head">
            <button
              type="button"
              aria-label="Open menu"
              aria-expanded={drawer}
              className="ws-mobile ws-round"
              onClick={() => setDrawer(true)}
            >
              <Menu />
            </button>
            <h1>{tabTitle(tab)}</h1>
            {scoped && repos.length > 0 && (
              <label className="ws-select-repo">
                <FolderGit2 size={17} />
                <select
                  aria-label="Repository"
                  value={missing ? '' : repo?.id}
                  onChange={(e) => navigate(route(tab, { repo: e.target.value }))}
                >
                  {missing && (
                    <option value="" disabled>
                      Select repository
                    </option>
                  )}
                  {repos.map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.owner ? r.owner + ' / ' : ''}
                      {r.name}
                      {r.branch ? ' · ' + r.branch : ''}
                      {r.status !== 'ready' ? ' (' + r.status + ')' : ''}
                    </option>
                  ))}
                </select>
                <ChevronDown size={15} />
              </label>
            )}
            <button
              type="button"
              aria-label={'Switch to ' + (theme === 'dark' ? 'light' : 'dark') + ' mode'}
              className="ws-round"
              onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
            >
              {theme === 'dark' ? <Sun /> : <Moon />}
            </button>
            {tab !== 'connect' && (
              <Link
                aria-label="Connect repository"
                to={route('connect')}
                className="ws-btn primary ws-header-cta"
              >
                <Plus />
                <span>Connect repository</span>
              </Link>
            )}
          </header>
          <main className={'ws-main ws-page-' + tab}>
            <ErrorBox error={error} reload={reload} />
            {loading ? (
              <Skeleton />
            ) : missing ? (
              <div className="ws-panel ws-pad">
                <p>Repository unavailable or still connecting.</p>
                <div className="ws-actions">
                  <button type="button" className="ws-btn" onClick={reload}>
                    Refresh
                  </button>
                  <Link className="ws-btn" to={route('repositories')}>
                    All repositories
                  </Link>
                </div>
              </div>
            ) : (
              <Suspense fallback={<Skeleton />}>
                <Routes>
                  <Route index element={<Dashboard />} />
                  <Route path="repositories" element={<Repositories />} />
                  <Route path="repositories/:id" element={<RepositoryDetails />} />
                  <Route path="connect" element={<Connect />} />
                  <Route path="settings" element={<Settings />} />
                  <Route
                    path="chat"
                    element={
                      <RepoGate>
                        <Assistant key={'chat-' + repo?.id} />
                      </RepoGate>
                    }
                  />
                  <Route
                    path="bugs"
                    element={
                      <RepoGate>
                        <Assistant key={'bugs-' + repo?.id} bugs />
                      </RepoGate>
                    }
                  />
                  <Route
                    path="explorer"
                    element={
                      <RepoGate>
                        <Explorer key={repo?.id} />
                      </RepoGate>
                    }
                  />
                  <Route
                    path="architecture"
                    element={
                      <RepoGate>
                        <Graph key={'arch-' + repo?.id} />
                      </RepoGate>
                    }
                  />
                  <Route
                    path="impact"
                    element={
                      <RepoGate>
                        <Graph key={'impact-' + repo?.id} impact />
                      </RepoGate>
                    }
                  />
                  <Route path="*" element={<Navigate to="/app" replace />} />
                </Routes>
              </Suspense>
            )}
          </main>
        </div>
        {toast && (
          <div role="status" className={'ws-toast' + (toast.failed ? ' failure' : '')}>
            {toast.failed ? <CircleAlert /> : <CheckCircle2 />}
            {toast.text}
            <button type="button" aria-label="Dismiss" className="ws-round" onClick={() => setToast(null)}>
              <X />
            </button>
          </div>
        )}
      </div>
    </Session.Provider>
  )
}
