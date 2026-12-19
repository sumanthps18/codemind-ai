import { useState } from 'react'
import { Link } from 'react-router-dom'
import {
  ArrowRight,
  ChevronDown,
  FileCode2,
  Network,
  FolderGit2,
  Bug,
  GitBranch,
  Sun,
  Moon,
  Menu,
  X,
  LayoutDashboard,
  Sparkles,
  Database,
  Code2,
  Braces,
  Github,
  SearchCode,
  Workflow,
  MessagesSquare,
  ArrowUp,
  FileText,
  Box,
  PanelLeft,
  UserRound,
  Settings,
  GitFork,
  Ellipsis,
  Layers3,
} from 'lucide-react'
import Logo from './Logo'
import './landing.css'

const features = [
  [
    MessagesSquare,
    'Ask your codebase',
    'Follow a workflow across files with answers linked to specific lines of source.',
  ],
  [
    SearchCode,
    'Explore source files',
    'Jump from a directory tree to highlighted code, definitions, and imports.',
  ],
  [Bug, 'Investigate a bug', 'Trace errors and logs to possible causes and plan what to verify next.'],
  [
    Network,
    'Map the architecture',
    'See how modules, routes and data models fit together in an interactive graph.',
  ],
  [
    GitBranch,
    'Check change impact',
    'Find importers, related callers and connected tests before you edit.',
  ],
  [Layers3, 'Keep the index current', 'Refresh a branch and reuse indexed files that haven’t changed.'],
]
const links = [
  ['Features', 'features'],
  ['How it works', 'how-it-works'],
  ['Technology', 'technology'],
]

function Constellation() {
  return (
    <div className="cm-art" aria-hidden="true">
      <svg viewBox="0 0 1500 660" preserveAspectRatio="none">
        <defs>
          <linearGradient id="ribbon">
            <stop stopColor="#9279fa" />
            <stop offset=".5" stopColor="#8970fc" stopOpacity=".15" />
            <stop offset="1" stopColor="#6b9bff" />
          </linearGradient>
        </defs>
        {Array.from({ length: 23 }, (_, i) => (
          <path
            key={i}
            fill="none"
            stroke="url(#ribbon)"
            strokeOpacity={0.18 + i * 0.006}
            strokeWidth=".95"
            d={
              'M-30 ' +
              (258 + i * 9) +
              ' C210 ' +
              (515 + i * 6) +
              ' 290 ' +
              (265 + i * 15) +
              ' 518 ' +
              (450 + i * 10) +
              ' S942 ' +
              (685 - i * 6) +
              ' 1120 ' +
              (425 + i * 6) +
              ' S1350 ' +
              (448 - i * 6) +
              ' 1530 ' +
              (250 + i * 9)
            }
          />
        ))}
      </svg>
      {[
        [Github, 'github'],
        [Code2, 'code'],
        [Database, 'database'],
        [GitBranch, 'branch'],
      ].map(([Icon, key]) => (
        <span key={key} className={'cm-float cm-' + key}>
          <Icon strokeWidth={2.15} />
        </span>
      ))}
      <i />
      <i />
      <i />
      <i />
    </div>
  )
}

// An illustrative example with self-contained snippets. Never exposed as workspace data.
const sample = [
  [
    'app.py',
    'from fastapi import FastAPI\nfrom users import get_user\n\napp = FastAPI()\n\n@app.get("/users/{user_id}")\ndef profile(user_id: int):\n    return get_user(user_id)',
  ],
  ['users.py', 'from database import users\n\ndef get_user(user_id):\n    return users.get(user_id)'],
  ['database.py', 'users = {1: {"name": "Alex"}}'],
]
function ProductExample() {
  const [source, setSource] = useState(null)
  return (
    <section className="cm-example" aria-label="Illustrative example workspace">
      <div className="cm-screen">
        <aside>
          <Logo inverse />
          {[
            [LayoutDashboard, 'Dashboard'],
            [FolderGit2, 'Repositories'],
            [Sparkles, 'AI Assistant'],
            [FileCode2, 'Code Explorer'],
            [Bug, 'Bug Investigation'],
            [Network, 'Architecture'],
            [GitBranch, 'Change Impact'],
            [Settings, 'Settings'],
          ].map(([Icon, label]) => (
            <div key={label} className={label === 'AI Assistant' ? 'current' : ''}>
              <Icon size={17} />
              {label}
            </div>
          ))}
        </aside>
        <section className="cm-demo-body">
          <div className="cm-demo-top">
            <PanelLeft size={18} />
            <b>AI Assistant</b>
            <span>
              <Github size={15} /> profile-api <ChevronDown size={14} />
            </span>
            <em>Example project</em>
          </div>
          <div className="cm-demo-chat">
            <div className="cm-question">
              <span>How does this API load a user profile?</span>
              <i>
                <UserRound size={18} />
              </i>
            </div>
            <div className="cm-answer">
              <i>
                <Sparkles size={17} />
              </i>
              <div>
                <strong>CodeMind AI</strong>
                <p>
                  The <code>GET /users/{'{user_id}'}</code> route in <b>app.py</b> passes the ID to{' '}
                  <code>get_user()</code>. That function looks up the profile in an in-memory dictionary.
                </p>
                <div className="cm-example-files">
                  {sample.map(([path], i) => (
                    <button
                      aria-pressed={source === i}
                      key={path}
                      onClick={() => setSource(source === i ? null : i)}
                    >
                      <FileCode2 size={14} />
                      {path}
                    </button>
                  ))}
                </div>
                {source !== null && <pre>{sample[source][1]}</pre>}
              </div>
            </div>
            <div className="cm-demo-prompt">
              Ask about your codebase…
              <ArrowUp size={20} />
            </div>
          </div>
        </section>
        <div className="cm-map">
          <div>
            <Workflow size={17} /> Request flow <Ellipsis size={16} />
          </div>
          <section>
            {[
              [Box, 'API route', 'app.py'],
              [Braces, 'User lookup', 'users.py'],
              [Database, 'User data', 'database.py'],
            ].map(([Icon, title, label], i) => (
              <button
                key={label}
                aria-pressed={source === i}
                onClick={() => setSource(source === i ? null : i)}
              >
                <i>
                  <Icon size={19} />
                </i>
                <span>
                  {title}
                  <small>{label}</small>
                </span>
              </button>
            ))}
          </section>
        </div>
      </div>
    </section>
  )
}

export default function Landing({ theme, setTheme, user }) {
  const [open, setOpen] = useState(false)
  const start = user ? '/app' : '/register'
  return (
    <div className="cm-site">
      <div className="cm-sky">
        <header>
          <nav>
            <Link to="/">
              <Logo />
            </Link>
            <div className={'cm-nav' + (open ? ' open' : '')}>
              {links.map(([title, id]) => (
                <a key={id} href={'#' + id} onClick={() => setOpen(false)}>
                  {title}
                </a>
              ))}
            </div>
            <div className="cm-actions">
              <button
                aria-label="Switch theme"
                onClick={() => setTheme(theme === 'dark' ? 'light' : 'dark')}
              >
                {theme === 'dark' ? <Sun size={19} /> : <Moon size={19} />}
              </button>
              {!user && <Link to="/login">Sign in</Link>}
              <Link to={start} className="cm-start">
                {user ? 'Dashboard' : 'Get Started'}
                <ArrowRight size={16} />
              </Link>
              <button
                className="cm-menu"
                aria-expanded={open}
                aria-label="Menu"
                onClick={() => setOpen(!open)}
              >
                {open ? <X /> : <Menu />}
              </button>
            </div>
          </nav>
        </header>
        <main>
          <section className="cm-hero">
            <Constellation />
            <div className="cm-hero-copy">
              <span className="cm-tag">
                <Sparkles size={16} fill="currentColor" /> AI-powered project intelligence
              </span>
              <h1>
                Your Entire Codebase.
                <br />
                <span>Finally Understood.</span>
              </h1>
              <p>
                Connect your repository and let AI explain, investigate and understand your software
                projects.
              </p>
              <div>
                <Link className="cm-btn" to={start}>
                  {user ? 'Open dashboard' : 'Get Started'}
                  <ArrowRight size={18} />
                </Link>
                <a className="cm-outline" href="#features">
                  Explore Features
                  <ChevronDown size={17} />
                </a>
              </div>
            </div>
          </section>
          <ProductExample />
        </main>
      </div>
      <section className="cm-section" id="features">
        <small>Features</small>
        <h2>From a question to the exact line.</h2>
        <div className="cm-cards">
          {features.map(([Icon, title, text]) => (
            <article key={title}>
              <i>
                <Icon size={23} />
              </i>
              <h3>{title}</h3>
              <p>{text}</p>
            </article>
          ))}
        </div>
      </section>
      <section className="cm-steps" id="how-it-works">
        <div className="cm-section">
          <small>How it works</small>
          <h2>Get to know a project in three steps.</h2>
          <div className="cm-cards">
            {[
              [
                GitFork,
                'Connect a repository',
                'Choose a GitHub branch or upload a ZIP. Set exclusions for files you want to skip.',
              ],
              [
                FileText,
                'Index the source',
                'CodeMind reads the files, identifies symbols and maps imports without running your project.',
              ],
              [
                Sparkles,
                'Ask and verify',
                'Ask about an implementation, then open the cited files to check the answer yourself.',
              ],
            ].map(([Icon, title, text], i) => (
              <article key={title}>
                <small>
                  0{i + 1} <Icon size={20} />
                </small>
                <h3>{title}</h3>
                <p>{text}</p>
              </article>
            ))}
          </div>
        </div>
      </section>
      <section className="cm-section" id="technology">
        <small>Technology</small>
        <h2>How CodeMind finds relevant code</h2>
        <p>
          Tree-sitter identifies code boundaries. Sentence Transformers and PostgreSQL with pgvector support
          semantic search alongside keyword matches. CodeMind uses indexed sources by default. If you opt in
          to a language model, it receives your question and relevant code excerpts.
        </p>
        <Link className="cm-btn" to={start}>
          Get Started
          <ArrowRight size={18} />
        </Link>
      </section>
      <footer>
        <Link to="/">
          <Logo />
        </Link>
        {links.map(([title, id]) => (
          <a key={id} href={'#' + id}>
            {title}
          </a>
        ))}
      </footer>
    </div>
  )
}
