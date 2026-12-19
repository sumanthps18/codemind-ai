// @vitest-environment jsdom
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, configure, fireEvent, render, screen, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { BrowserRouter } from 'react-router-dom'
import App from './App'

// Exercise App, Auth, Landing and the actual API client. Workspace has its own interaction tests.
vi.mock('./workspace/Workspace', () => ({
  default: ({ user, logout }) => (
    <main>
      <h1>Workspace for {user.name}</h1>
      <button onClick={logout}>Sign out</button>
    </main>
  ),
}))

const account = { id: 9, name: 'Sam Example', email: 'sam@example.org' }
const password = 'sample only password'
const response = (status, body) => ({ status, json: async () => body })
const fetchMock = vi.fn()

function mount(path) {
  history.replaceState({}, '', path)
  render(
    <BrowserRouter>
      <App />
    </BrowserRouter>,
  )
  return userEvent.setup()
}
function fill(field, value) {
  fireEvent.change(field, { target: { value } })
}
function checkPost(path, body) {
  const [url, options] = fetchMock.mock.calls.at(-1)
  expect(url.endsWith('/api/auth/' + path)).toBe(true)
  expect(options.method).toBe('POST')
  expect(options.credentials).toBe('include')
  expect(JSON.parse(options.body)).toEqual(body)
}

configure({ asyncUtilTimeout: 5000 })
beforeEach(() => {
  vi.stubGlobal('fetch', fetchMock)
  fetchMock.mockResolvedValue(response(401, { detail: 'Sign in required.' }))
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  fetchMock.mockReset()
  localStorage.clear()
  history.replaceState({}, '', '/')
})

describe('Landing page and session navigation', { timeout: 20000 }, () => {
  it('keeps public navigation available offline and saves appearance preferences', async () => {
    const person = mount('/')
    const main = within(screen.getByRole('main'))
    main.getByRole('heading', { name: 'Your Entire Codebase. Finally Understood.' })
    const features = main.getByRole('link', { name: 'Explore Features' })
    expect(features.hash).toBe('#features')
    expect(document.querySelector(features.hash)).not.toBeNull()
    expect(screen.getByRole('link', { name: 'Sign in' }).pathname).toBe('/login')
    await person.click(screen.getByRole('button', { name: 'Switch theme' }))
    expect(localStorage.getItem('cm-theme')).toBe('dark')
    expect(document.documentElement.dataset.theme).toBe('dark')
    expect(fetchMock).not.toHaveBeenCalled()
    await person.click(main.getByRole('link', { name: 'Get Started' }))
    await screen.findByText('Create your account')
    expect(location.pathname).toBe('/register')
  })

  it('keeps a rejected visitor out of protected routes', async () => {
    mount('/app/explorer?repo=4')
    await screen.findByText('Welcome back')
    expect(location.pathname).toBe('/login')
    expect(fetchMock.mock.calls[0][0]).toMatch(/\/api\/auth\/me$/)
    expect(screen.queryByText(/Workspace for/)).toBeNull()
  })

  it('distinguishes a server outage from a missing session and supports retry and logout', async () => {
    fetchMock
      .mockResolvedValueOnce(response(503, { detail: 'Unavailable' }))
      .mockResolvedValueOnce(response(200, account))
      .mockResolvedValueOnce(response(200, { ok: true }))
    const person = mount('/app/settings')
    expect((await screen.findByRole('alert')).textContent).toBe('Unavailable')
    expect(location.pathname).toBe('/app/settings')
    await person.click(screen.getByRole('button', { name: 'Retry' }))
    await screen.findByText('Workspace for Sam Example')
    await person.click(screen.getByRole('button', { name: 'Sign out' }))
    await screen.findByText('Welcome back')
    expect(fetchMock.mock.calls.at(-1)[0]).toMatch(/\/api\/auth\/logout$/)
    expect(location.pathname).toBe('/login')
  })

  it('validates the display name and opens the workspace only after registration succeeds', async () => {
    const person = mount('/register')
    fill(screen.getByLabelText('Name'), '   ')
    fill(screen.getByLabelText('Email'), account.email)
    const input = screen.getByPlaceholderText('At least 10 characters')
    expect(input.minLength).toBe(10)
    fill(input, password)
    const submit = screen.getByRole('button', { name: 'Create account' })
    await person.click(submit)
    await screen.findByText('Enter your name.')
    expect(fetchMock).toHaveBeenCalledTimes(1)
    fill(screen.getByLabelText('Name'), account.name)
    fetchMock.mockResolvedValueOnce(response(201, account))
    await person.click(submit)
    await screen.findByText('Workspace for Sam Example')
    expect(location.pathname).toBe('/app')
    checkPost('register', { name: account.name, email: account.email, password })
  })

  it('shows failed sign-ins and accepts valid credentials on retry', async () => {
    const person = mount('/login')
    const input = screen.getByPlaceholderText('Your password')
    expect(input.type).toBe('password')
    await person.click(screen.getByRole('button', { name: 'Show password' }))
    expect(input.type).toBe('text')
    fill(screen.getByLabelText('Email'), account.email)
    fill(input, 'invalid')
    const submit = screen.getByRole('button', { name: 'Sign in' })
    fetchMock.mockResolvedValueOnce(response(401, { detail: 'Incorrect credentials.' }))
    await person.click(submit)
    await screen.findByText('Incorrect credentials.')
    expect(location.pathname).toBe('/login')
    fill(input, password)
    fetchMock.mockResolvedValueOnce(response(200, account))
    await person.click(submit)
    await screen.findByText('Workspace for Sam Example')
    checkPost('login', { email: account.email, password })
  })

  it('requests a recovery email without sending a password', async () => {
    const person = mount('/login')
    await person.click(screen.getByRole('link', { name: 'Forgot password?' }))
    expect(location.pathname).toBe('/forgot-password')
    fetchMock.mockResolvedValueOnce(response(200, { message: 'Check your email.' }))
    fill(screen.getByLabelText('Email'), account.email)
    await person.click(screen.getByRole('button', { name: 'Send reset link' }))
    await screen.findByText('Check your email.')
    checkPost('forgot-password', { email: account.email })
  })

  it('takes the reset token from the URL fragment and submits it only in the POST body', async () => {
    const token = 'example-reset-token-for-component-test'
    const person = mount('/reset-password#token=' + token)
    fetchMock.mockResolvedValueOnce(response(200, { ok: true }))
    fill(screen.getByPlaceholderText('At least 10 characters'), password)
    await person.click(screen.getByRole('button', { name: 'Reset password' }))
    await screen.findByText('Password updated. Sign in with your new password.')
    checkPost('reset-password', { password, token })
    expect(fetchMock.mock.calls.every(([url]) => !url.includes(token))).toBe(true)
    await person.click(screen.getByRole('link', { name: 'Sign in' }))
    expect(location.pathname).toBe('/login')
  })
})
