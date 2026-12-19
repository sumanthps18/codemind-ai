import { useEffect, useRef } from 'react'
import Markdown from 'react-markdown'
import { Link } from 'react-router-dom'
import { FileCode2 } from 'lucide-react'
import Prism from 'react-syntax-highlighter/dist/esm/prism-light'
import theme from 'react-syntax-highlighter/dist/esm/styles/prism/vsc-dark-plus'
import javascript from 'react-syntax-highlighter/dist/esm/languages/prism/javascript'
import typescript from 'react-syntax-highlighter/dist/esm/languages/prism/typescript'
import jsx from 'react-syntax-highlighter/dist/esm/languages/prism/jsx'
import tsx from 'react-syntax-highlighter/dist/esm/languages/prism/tsx'
import python from 'react-syntax-highlighter/dist/esm/languages/prism/python'
import json from 'react-syntax-highlighter/dist/esm/languages/prism/json'
import css from 'react-syntax-highlighter/dist/esm/languages/prism/css'
import sql from 'react-syntax-highlighter/dist/esm/languages/prism/sql'
import bash from 'react-syntax-highlighter/dist/esm/languages/prism/bash'
import java from 'react-syntax-highlighter/dist/esm/languages/prism/java'
import go from 'react-syntax-highlighter/dist/esm/languages/prism/go'
import { CopyButton, sourceLink, useWorkspace } from './shared'

const langs = { javascript, typescript, jsx, tsx, python, json, css, sql, bash, java, go }
for (const [id, grammar] of Object.entries(langs)) Prism.registerLanguage(id, grammar)

export function Source({ code, language, path, start, end, first = 1, wrap = false }) {
  const view = useRef()
  useEffect(() => {
    const node = view.current.querySelector('[data-target]')
    view.current.scrollTop = node ? Math.max(0, node.offsetTop - 60) : 0
  }, [code, start, end])
  const syntax = /\.[jt]sx$/.test(path) ? path.split('.').pop() : language?.toLowerCase()
  // Very large text and minified lines can lock up browser syntax grammars.
  const plain = code.length > 90000 || /[^\n]{2000}/.test(code)
  return (
    <div className="ws-code" ref={view}>
      <Prism
        style={theme}
        language={plain ? 'text' : syntax || 'text'}
        showLineNumbers={Boolean(path)}
        startingLineNumber={first}
        wrapLines
        wrapLongLines={wrap}
        customStyle={{
          background: 'transparent',
          fontSize: '13px',
          lineHeight: 1.65,
          margin: 0,
          overflow: 'visible',
          padding: '16px 0',
        }}
        codeTagProps={{
          style: { whiteSpace: wrap ? 'pre-wrap' : 'pre', fontFamily: 'Consolas, monospace' },
        }}
        lineProps={(line) => ({
          'data-target': line === start || undefined,
          className:
            start && line >= start && line <= (end || start) ? 'ws-code-line marked' : 'ws-code-line',
        })}
      >
        {code}
      </Prism>
    </div>
  )
}
function Block({ node }) {
  const ast = node.children[0]
  const language = ast.properties?.className?.[0]?.replace(/^language-/, '')
  const code = (ast.children?.[0]?.value || '').replace(/\n$/, '')
  return (
    <div className="ws-block">
      <div className="ws-row">
        <small>{language || 'Code'}</small>
        <CopyButton value={code} label="Copy code" />
      </div>
      <Source code={code} language={language} />
    </div>
  )
}
export function Answer({ answer, mode, sources = [], snippets = false }) {
  const { repo } = useWorkspace()
  return (
    <div className="ws-answer">
      <small>
        {mode === 'llm'
          ? 'AI response'
          : mode === 'insufficient'
            ? 'Insufficient context'
            : 'Source matches · No language model used'}
      </small>
      <Markdown skipHtml disallowedElements={['a', 'img']} unwrapDisallowed components={{ pre: Block }}>
        {answer}
      </Markdown>
      {sources.length > 0 && (
        <div className="ws-sources">
          <strong>Sources</strong>
          {sources.map((s, i) => (
            <div key={i}>
              <Link to={sourceLink(repo.id, s)}>
                <FileCode2 />[{i + 1}] {s.path} · L{s.start_line}–{s.end_line}
              </Link>
              {snippets && s.snippet && (
                <details>
                  <summary>Show snippet</summary>
                  <Source path={s.path} first={s.start_line} code={s.snippet} language={s.language} />
                </details>
              )}
            </div>
          ))}
        </div>
      )}
    </div>
  )
}
