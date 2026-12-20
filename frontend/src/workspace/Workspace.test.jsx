// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { cleanup, configure, fireEvent, render, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import Workspace from './Workspace'
import './Assistant'
import './Explorer'
import './Graph'
import { api, upload } from '../api'

vi.mock('../api', () => ({ api: vi.fn(), upload: vi.fn() }))
configure({ asyncUtilTimeout: 5000 })
const user = {
  id: 1,
  name: 'Sam Example',
  email: 'sam@example.org',
  provider: 'evidence',
  github_enabled: false,
}
const gemini = { ...user, llm_provider: 'gemini', llm_model: 'gemini-test' }
const repo = {
  id: 4,
  source: 'zip',
  name: 'tiny-server',
  owner: 'Sam',
  frameworks: ['FastAPI'],
  status: 'ready',
  language: 'Python',
  file_count: 3,
  function_count: 8,
  class_count: 1,
  overview: {},
  sha: 'abc',
}
const citation = { path: 'main.py', start_line: 1, end_line: 2, language: 'Python', sha: 'abc' }
let responses
function mount(page = '/app', profile = user) {
  render(
    <MemoryRouter initialEntries={[page]}>
      <Routes>
        <Route
          path="/app/*"
          element={
            <Workspace user={profile} theme="light" logout={vi.fn()} setTheme={vi.fn()} setUser={vi.fn()} />
          }
        />
      </Routes>
    </MemoryRouter>,
  )
  return userEvent.setup()
}
beforeEach(() => {
  responses = {
    '/repositories': [repo],
    '/conversations?limit=4': [],
    '/conversations/count': { count: 0 },
  }
  api.mockImplementation(async (path) => {
    if (!(path in responses)) throw Error('Unexpected request ' + path)
    return responses[path]
  })
})
afterEach(() => {
  cleanup()
  vi.resetAllMocks()
  vi.unstubAllGlobals()
})

describe('Workspace', { timeout: 20000 }, () => {
  it('renders totals and navigates from dashboard to details', async () => {
    const person = mount()
    await screen.findByText('Welcome back, Sam!')
    await person.click(screen.getByRole('link', { name: 'View all' }))
    await person.type(await screen.findByRole('searchbox'), 'other')
    screen.getByText('No matching repositories')
    await person.clear(screen.getByRole('searchbox'))
    await person.click(screen.getByText('tiny-server'))
    screen.getByRole('button', { name: 'Reindex' })
    screen.getByText('8 functions')
  })
  it('gates repository tools when no repository exists', async () => {
    responses['/repositories'] = []
    mount('/app/architecture')
    await screen.findByText('Connect your first repository')
    expect(api).toHaveBeenCalledTimes(1)
  })
  it('rejects unsupported URLs and invalid files before uploading', async () => {
    const person = mount('/app/connect')
    await person.type(await screen.findByLabelText('Repository URL'), 'https://other.test/owner/project')
    await person.click(screen.getByRole('button', { name: 'Preview repository' }))
    await screen.findByText(/Use a GitHub repository URL/)
    await person.click(screen.getByRole('button', { name: 'Upload ZIP' }))
    fireEvent.change(screen.getByLabelText('Choose ZIP file'), {
      target: { files: [new File(['bad'], 'bad.txt')] },
    })
    screen.getByText(/Select a non-empty/)
    expect(api).toHaveBeenCalledTimes(1)
    expect(upload).not.toHaveBeenCalled()
  })
  it('sends a previewed GitHub URL with the selected branch', async () => {
    const url = 'https://github.com/org/project'
    responses['/repositories/preview'] = {
      owner: 'org',
      name: 'project',
      default_branch: 'main',
      branches: ['main', 'dev'],
    }
    responses['/repositories/connect'] = repo
    const person = mount('/app/connect')
    await person.type(await screen.findByLabelText('Repository URL'), url)
    await person.click(screen.getByRole('button', { name: 'Preview repository' }))
    await person.selectOptions(await screen.findByLabelText('Branch'), 'dev')
    await person.click(screen.getByRole('button', { name: 'Connect and index' }))
    expect(api).toHaveBeenCalledWith('/repositories/connect', {
      method: 'POST',
      body: { url, branch: 'dev', exclusions: [] },
    })
    await screen.findByText('Repository connected')
  })
  it('sends the question and opens a versioned citation without loading external content', async () => {
    responses['/conversations?repository_id=4&limit=20&offset=0'] = []
    responses['/chat'] = { conversation_id: 9 }
    responses['/conversations/9'] = {
      repository_id: 4,
      messages: [
        {
          id: 1,
          role: 'assistant',
          content: 'See this file. ![img](https://other.test/leak) [external link](https://other.test)',
          mode: 'llm',
          sources: [citation],
        },
      ],
    }
    responses['/repositories/4/files'] = [{ path: 'main.py' }]
    responses['/repositories/4/files/content?path=main.py&sha=abc'] = {
      path: 'main.py',
      content: 'def main():\n    return 1',
      language: 'Python',
      symbols: [],
      endpoints: [],
      dependencies: [],
      imported_by: [],
    }
    const person = mount('/app/chat?repo=4', { ...user, provider: 'default', llm_model: 'example-model' })
    const input = await screen.findByLabelText('Ask about your code', {}, { timeout: 7000 })
    screen.getByText('Evidence mode · Indexed code and references')
    await person.type(input, 'Where is main?{Enter}')
    await waitFor(() =>
      expect(api).toHaveBeenCalledWith('/chat', {
        method: 'POST',
        body: expect.objectContaining({ repository_id: 4, question: 'Where is main?' }),
      }),
    )
    const source = await screen.findByRole('link', { name: /main.py · L1/ })
    expect(document.querySelector('.ws-answer img, .ws-answer a[href^="https:"]')).toBeNull()
    await person.click(source)
    await screen.findByText('File insights')
    expect(document.querySelectorAll('.ws-code-line.marked').length).toBe(2)
  }, 15000)
  it('shows collapsed source filters and clears their scope before the next prompt', async () => {
    responses['/conversations?repository_id=4&limit=20&offset=0'] = []
    responses['/conversations/9'] = { repository_id: 4, messages: [] }
    let finish
    responses['/chat'] = new Promise((resolve) => {
      finish = resolve
    })
    const person = mount('/app/chat?repo=4&conversation=9')
    const input = await screen.findByLabelText('Ask about your code')
    const toggle = screen.getByRole('button', { name: 'Filter sources' })
    await person.click(toggle)
    await person.type(screen.getByLabelText('File path'), ' main.py ')
    await person.type(screen.getByLabelText('Language'), 'Python')
    await person.type(screen.getByLabelText('Function'), '  ')
    await person.click(toggle)
    expect(screen.queryByLabelText('File path')).toBeNull()
    screen.getByText('2 filters')
    screen.getByText('File path main.py · Language Python')
    const clear = screen.getByRole('button', { name: 'Clear source filters' })
    await person.type(input, 'What does main do?{Enter}')
    expect(clear.disabled).toBe(true)
    finish({ conversation_id: 9 })
    await waitFor(() => expect(clear.disabled).toBe(false))
    await person.click(clear)
    expect(document.activeElement).toBe(input)
    expect(screen.queryByText('2 filters')).toBeNull()
    await person.keyboard('Where are users stored?{Enter}')
    const requests = api.mock.calls.filter(([path]) => path === '/chat').map(([, options]) => options.body)
    const thread = { repository_id: 4, conversation_id: 9 }
    expect(requests).toEqual([
      { ...thread, question: 'What does main do?', filters: { path: 'main.py', language: 'Python' } },
      { ...thread, question: 'Where are users stored?', filters: {} },
    ])
  })
  it('requires details for a bug report', async () => {
    const person = mount('/app/bugs', { ...user, provider: 'default', llm_model: 'example-model' })
    await person.click(await screen.findByRole('button', { name: 'Investigate issue' }))
    expect(screen.queryByText(/may be shared with/)).toBeNull()
    await screen.findByText(/Describe the issue, paste an error/)
    expect(api).toHaveBeenCalledTimes(1)
  })
  it('identifies the model that may receive an opted-in bug report', async () => {
    mount('/app/bugs', { ...user, provider: 'model', llm_model: 'example-model' })
    await screen.findByText(/report, log excerpts and relevant code may be shared with example-model/)
  })
  it.each(['/app/chat?repo=4', '/app/bugs', '/app/connect'])(
    'warns about free-tier data use for Gemini on %s',
    async (page) => {
      mount(page, { ...gemini, provider: 'gemini' })
      await screen.findByText(/Google may use submitted questions and code.*sensitive or confidential/)
    },
  )
  it('shows evidence mode in chat when the saved choice is for a different provider', async () => {
    mount('/app/chat?repo=4', { ...gemini, provider: 'model' })
    await screen.findByText('Evidence mode · Indexed code and references')
    expect(screen.queryByText(/Google may use/)).toBeNull()
  })
  it.each([
    ['default', 'example-model', false],
    ['model', null, false],
    ['model', 'example-model', true],
  ])(
    'displays the import warning only for active sharing (%s, %s)',
    async (provider, llm_model, active) => {
      mount('/app/connect', { ...user, provider, llm_model })
      const note = await screen.findByText(/Remove secrets before importing/)
      expect(note.textContent.includes('configured AI provider')).toBe(active)
    },
  )
  it('uploads a ZIP with exclusions and shows indexing progress', async () => {
    const queued = { ...repo, status: 'indexing', progress: 35 }
    responses['/repositories'] = [queued]
    upload.mockImplementation(async (url, body, report) => {
      report(100)
      return queued
    })
    const person = mount('/app/connect?method=zip')
    const input = await screen.findByLabelText('Choose ZIP file')
    await person.upload(input, new File(['archive'], 'tiny-server.zip', { type: 'application/zip' }))
    await person.click(screen.getByText('Exclude files and folders'))
    await person.type(screen.getByLabelText(/Additional patterns/), 'docs/*')
    await person.click(screen.getByRole('button', { name: 'Upload and index' }))
    await screen.findByText(/35%/)
    expect(upload.mock.calls[0][1].get('exclusions')).toBe('docs/*')
    expect(upload.mock.calls[0][1].get('file').name).toBe('tiny-server.zip')
  })
  it.each([
    ['model', { ...user, llm_model: 'example-model' }],
    ['gemini', gemini],
  ])('opts into %s only on save and without credentials', async (provider, profile) => {
    responses['/auth/me'] = { ...profile, provider }
    const person = mount('/app/settings', profile)
    await person.selectOptions(await screen.findByLabelText('Answer preference'), provider)
    expect(api).not.toHaveBeenCalledWith('/auth/me', expect.anything())
    await person.click(screen.getByRole('button', { name: 'Save changes' }))
    await screen.findByText('Settings saved')
    expect(api).toHaveBeenCalledWith('/auth/me', {
      method: 'PATCH',
      body: { name: user.name, provider },
    })
  })
  it.each([
    ['model', 'Model answers', { ...user, llm_model: null }],
    ['gemini', 'Gemini answers', { ...user, llm_model: null, llm_provider: null }],
  ])('allows opt-out while %s is unavailable', async (provider, label, profile) => {
    responses['/auth/me'] = user
    const person = mount('/app/settings', { ...profile, provider })
    await screen.findByText(new RegExp(label + ' will resume'))
    expect(screen.getByRole('option', { name: /Paused/, selected: true }).disabled).toBe(true)
    await person.selectOptions(screen.getByLabelText('Answer preference'), 'evidence')
    await person.click(screen.getByRole('button', { name: 'Save changes' }))
    await screen.findByText('Settings saved')
    expect(api).toHaveBeenCalledWith('/auth/me', {
      method: 'PATCH',
      body: { name: user.name, provider: 'evidence' },
    })
  })
  it('turns off active Gemini sharing by saving evidence mode', async () => {
    responses['/auth/me'] = gemini
    const person = mount('/app/settings', { ...gemini, provider: 'gemini' })
    const choice = await screen.findByLabelText('Answer preference')
    expect(choice.value).toBe('gemini')
    await person.selectOptions(choice, 'evidence')
    await person.click(screen.getByRole('button', { name: 'Save changes' }))
    await screen.findByText('Settings saved')
    expect(api).toHaveBeenCalledWith('/auth/me', {
      method: 'PATCH',
      body: { name: user.name, provider: 'evidence' },
    })
  })
  it.each([
    { ...user, provider: 'model', llm_model: 'example-model' },
    { ...gemini, provider: 'gemini' },
  ])('does not resubmit a saved $provider preference on a display name change', async (profile) => {
    responses['/auth/me'] = { ...profile, name: 'New name' }
    const person = mount('/app/settings', profile)
    const name = await screen.findByLabelText('Display name')
    await person.clear(name)
    await person.type(name, 'New name')
    await person.click(screen.getByRole('button', { name: 'Save changes' }))
    await screen.findByText('Settings saved')
    expect(api).toHaveBeenCalledWith('/auth/me', {
      method: 'PATCH',
      body: { name: 'New name' },
    })
  })
  it('uses a parsed symbol for impact analysis and resets the summary on a file change', async () => {
    vi.stubGlobal(
      'ResizeObserver',
      class {
        observe() {}
        unobserve() {}
        disconnect() {}
      },
    )
    responses['/repositories/4/architecture'] = {
      overview: { models: [] },
      files: [
        {
          path: 'main.py',
          symbols: [{ name: 'start', kind: 'function' }],
          endpoints: [],
          dependencies: [{ name: 'util', target: 'util.py' }],
        },
        { path: 'util.py', symbols: [], endpoints: [], dependencies: [] },
      ],
    }
    responses['/impact/analyze'] = {
      summary: 'Verify the helper',
      limitations: ['Static evidence'],
      functions: [],
      endpoints: [],
      tests: [],
      models: [],
      related: [],
      imported_by: [],
      direct: ['util.py'],
    }
    const person = mount('/app/impact')
    await person.selectOptions(await screen.findByLabelText('Symbol'), 'start')
    await person.click(screen.getByRole('button', { name: 'Analyze impact' }))
    await screen.findByText('Verify the helper')
    expect(api).toHaveBeenCalledWith('/impact/analyze', {
      method: 'POST',
      body: { repository_id: 4, path: 'main.py', symbol: 'start' },
    })
    await person.selectOptions(screen.getByLabelText('File'), 'util.py')
    expect(screen.queryByText('Verify the helper')).toBeNull()
  })
})
