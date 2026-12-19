import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { LoginPage, ResetPage, SignupPage, VerifyPage } from '../Auth'
import { str } from '../../i18n'

vi.mock('../../features/auth/AuthContext', () => ({
  useAuth: () => ({ login: vi.fn() }),
}))

vi.mock('../../components/Toast', () => ({
  useToast: () => ({ toast: vi.fn() }),
}))

// ResetPage reads the token from window.location, so the test controls the
// real location before rendering inside a router.
function renderPageWithLocation(el: React.ReactNode, location = '') {
  if (location) window.history.replaceState({}, '', `/${location}`)
  else window.history.replaceState({}, '', '/')
  return render(<MemoryRouter>{el}</MemoryRouter>)
}

describe('auth field attributes (ticket 24)', () => {
  it('login: email + current-password autocomplete, show/hide toggle', () => {
    renderPageWithLocation(<LoginPage />)
    const email = screen.getByLabelText(str.email) as HTMLInputElement
    const password = screen.getByLabelText(str.password) as HTMLInputElement
    expect(email).toHaveAttribute('autocomplete', 'email')
    expect(password).toHaveAttribute('autocomplete', 'current-password')
    expect(password.type).toBe('password')

    const toggle = screen.getByRole('button', { name: str.showPassword })
    expect(toggle).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(toggle)
    expect(password.type).toBe('text')
    expect(screen.getByRole('button', { name: str.hidePassword })).toHaveAttribute(
      'aria-pressed',
      'true',
    )
    fireEvent.click(screen.getByRole('button', { name: str.hidePassword }))
    expect(password.type).toBe('password')
  })

  it('signup: email + name + new-password autocomplete, toggles on both secrets', () => {
    const { container } = renderPageWithLocation(<SignupPage />)
    expect(screen.getByLabelText(str.email)).toHaveAttribute('autocomplete', 'email')
    expect(screen.getByLabelText(str.fullName)).toHaveAttribute('autocomplete', 'name')

    const secrets = container.querySelectorAll<HTMLInputElement>('input[autocomplete="new-password"]')
    expect(secrets.length).toBe(2)
    for (const input of secrets) {
      expect(input.type).toBe('password')
    }
    expect(screen.getAllByRole('button', { name: str.showPassword })).toHaveLength(2)
  })

  it('reset request: email autocomplete; confirm: new-password + toggle', () => {
    const { unmount } = renderPageWithLocation(<ResetPage />)
    expect(screen.getByLabelText(str.email)).toHaveAttribute('autocomplete', 'email')
    unmount()

    const { container } = renderPageWithLocation(<ResetPage />, '?token=abc')
    const secrets = container.querySelectorAll<HTMLInputElement>('input[autocomplete="new-password"]')
    expect(secrets.length).toBe(1)
    expect(secrets[0].type).toBe('password')
    fireEvent.click(screen.getByRole('button', { name: str.showPassword }))
    expect(secrets[0].type).toBe('text')
  })

  it('login: single form card, welcome heading + lede, forgot link — no aside, no note', () => {
    const { container } = renderPageWithLocation(<LoginPage />)
    expect(screen.getByRole('heading', { name: str.loginWelcome })).toBeInTheDocument()
    expect(screen.getByText(str.loginLede)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: str.forgotPassword })).toHaveAttribute('href', '/reset')
    expect(container.querySelector('.auth-card')).not.toBeNull()
    expect(container.querySelector('.auth-head, .auth-frame, aside')).toBeNull()
    expect(container.querySelector('.auth-note')).toBeNull()
  })

  it('password toggle: LTR wrap pins the pill opposite the input start, short visible label', () => {
    renderPageWithLocation(<LoginPage />)
    const password = screen.getByLabelText(str.password) as HTMLInputElement
    const wrap = password.closest('.password-wrap')
    expect(wrap).not.toBeNull()
    expect(wrap?.getAttribute('dir')).toBe('ltr')

    const toggle = screen.getByRole('button', { name: str.showPassword })
    expect(wrap?.contains(toggle)).toBe(true)
    expect(toggle).toHaveTextContent(str.showPasswordShort)
    expect(toggle).toHaveAttribute('aria-pressed', 'false')

    fireEvent.click(toggle)
    expect(password.type).toBe('text')
    expect(screen.getByRole('button', { name: str.hidePassword })).toHaveTextContent(
      str.hidePasswordShort,
    )
  })

  it('signup: muted note below/outside the card; strength meter before confirm', () => {
    const { container } = renderPageWithLocation(<SignupPage />)
    const single = container.querySelector('.auth-single')
    const card = container.querySelector('.auth-card')
    const note = container.querySelector('.auth-note')
    expect(card).not.toBeNull()
    expect(note).not.toBeNull()
    expect(card?.contains(note)).toBe(false)
    expect(note).toHaveTextContent(str.signupNote)
    expect(single?.children[0]).toBe(card)
    expect(single?.children[1]).toBe(note)

    const meter = screen.getByRole('meter', { name: str.pwStrength })
    const confirm = screen.getByLabelText(str.confirmPassword)
    expect(meter.compareDocumentPosition(confirm) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('verify: single card with lede and login/signup alt links, no note', () => {
    const { container } = renderPageWithLocation(<VerifyPage />)
    expect(screen.getByRole('heading', { name: str.verify })).toBeInTheDocument()
    expect(screen.getByText(str.verifyLede)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: str.login })).toHaveAttribute('href', '/login')
    expect(screen.getByRole('link', { name: str.signup })).toHaveAttribute('href', '/signup')
    expect(container.querySelector('.auth-card')).not.toBeNull()
    expect(container.querySelector('.auth-note')).toBeNull()
  })

  it('reset request: forgot heading + lede, submit label, alt links', () => {
    renderPageWithLocation(<ResetPage />)
    expect(screen.getByRole('heading', { name: str.forgotPassword })).toBeInTheDocument()
    expect(screen.getByText(str.resetLede)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: str.resetSendLink })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: str.login })).toHaveAttribute('href', '/login')
    expect(screen.getByRole('link', { name: str.signup })).toHaveAttribute('href', '/signup')
  })

  it('reset confirm submits new_password (the backend field name) and shows success', async () => {
    const fetchMock = vi.fn(async (_url: string, _init?: RequestInit) => {
      return new Response(JSON.stringify({ ok: true }), { status: 200 })
    })
    vi.stubGlobal('fetch', fetchMock)
    try {
      renderPageWithLocation(<ResetPage />, '?token=abc')
      fireEvent.change(screen.getByLabelText(str.passwordMinLabel), {
        target: { value: 'Longenough12!' },
      })
      fireEvent.click(screen.getByRole('button', { name: str.saveIdle }))
      expect(await screen.findByText(/تم التحديث/)).toBeInTheDocument()
      const call = fetchMock.mock.calls.find((c) => String(c[0]).includes('/auth/password-reset/confirm'))
      expect(call).toBeDefined()
      expect(JSON.parse(String(call?.[1]?.body))).toEqual({
        token: 'abc',
        new_password: 'Longenough12!',
      })
    } finally {
      vi.unstubAllGlobals()
    }
  })
})
