// @vitest-environment jsdom
import { afterEach, expect, it } from 'vitest'
import { MemoryRouter } from 'react-router-dom'
import { cleanup, render, screen } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { Session } from './shared'
import Settings from './Settings'

afterEach(cleanup)

function mount(profile) {
  const user = { name: 'Sam', email: 'sam@example.org', provider: 'evidence', ...profile }
  render(
    <MemoryRouter>
      <Session.Provider value={{ user, repos: [] }}>
        <Settings />
      </Session.Provider>
    </MemoryRouter>,
  )
  return userEvent.setup()
}

it('explains what is available before optional integrations are configured', () => {
  mount({ github_enabled: false, recovery_enabled: false })
  screen.getByText(/Email recovery is unavailable/)
  screen.getByText(/Private GitHub access is unavailable.*public repositories.*ZIP/)
  expect(screen.queryByRole('button', { name: 'Connect GitHub' })).toBeNull()
  screen.getByText(/No model is configured.*without sharing/)
  expect(screen.getByLabelText('Answer preference').disabled).toBe(true)
  expect(screen.queryByRole('option', { name: /Model answers/ })).toBeNull()
})

it('keeps legacy accounts in evidence mode and explains sharing before opt-in', async () => {
  const person = mount({
    github_enabled: true,
    recovery_enabled: true,
    llm_model: 'example-model',
    provider: 'default',
  })
  screen.getByText(/request an email reset link/)
  screen.getByRole('button', { name: 'Connect GitHub' })
  screen.getByRole('option', { name: /example-model/, selected: false })
  screen.getByRole('option', { name: 'Evidence only', selected: true })
  await person.selectOptions(screen.getByLabelText('Answer preference'), 'model')
  screen.getByText(/receive your questions, error reports, log excerpts and relevant code/)
  await person.selectOptions(screen.getByLabelText('Answer preference'), 'evidence')
  screen.getByText(/without sharing questions/)
  expect(screen.queryByText(/receive your questions/)).toBeNull()
})

it('requires fresh consent for Gemini after a previous model opt-in', async () => {
  const person = mount({ provider: 'model', llm_provider: 'gemini', llm_model: 'gemini-test' })
  const choice = screen.getByLabelText('Answer preference')
  expect(choice.value).toBe('evidence')
  screen.getByRole('option', { name: 'Gemini answers · gemini-test', selected: false })
  await person.selectOptions(choice, 'gemini')
  screen.getByText(/Google Gemini to receive your questions, error reports, log excerpts and relevant code/)
  screen.getByText(/free tier, Google may use submitted questions and code to improve its products/)
  screen.getByText(/Do not send sensitive or confidential/)
  await person.selectOptions(choice, 'evidence')
  screen.getByText(/without sharing questions/)
  expect(screen.queryByText(/Google may use/)).toBeNull()
})

it('does not apply a Gemini preference to another provider', () => {
  mount({ provider: 'gemini', llm_provider: 'openai', llm_model: 'other-model' })
  screen.getByRole('option', { name: 'Evidence only', selected: true })
  screen.getByRole('option', { name: /other-model/, selected: false })
})

it('avoids treating an ambiguous Gemini model as a legacy model', () => {
  mount({ provider: 'model', llm_model: 'google/gemini-test' })
  expect(screen.getByLabelText('Answer preference').disabled).toBe(true)
  screen.getByRole('option', { name: 'Evidence only', selected: true })
})

it('shows the linked GitHub account and avoids guessing recovery status on older profiles', () => {
  mount({ github_login: 'sam' })
  screen.getByText('Linked as @sam')
  screen.getByRole('button', { name: 'Disconnect GitHub' })
  expect(screen.queryByText(/Email recovery|email reset link/)).toBeNull()
})
