import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { Navbar } from '../Navbar'
import { ThemeToggle } from '../ThemeToggle'
import { str } from '../../i18n'

const { mockAuth } = vi.hoisted(() => ({ mockAuth: vi.fn() }))

vi.mock('../../features/auth/AuthContext', () => ({
  useAuth: () => mockAuth(),
}))

vi.mock('../../features/lang/lang', () => ({
  useLang: () => ({ lang: 'ar' as const, setLang: vi.fn() }),
}))

function renderNavbar() {
  return render(
    <MemoryRouter>
      <Navbar />
    </MemoryRouter>,
  )
}

afterEach(() => {
  document.documentElement.classList.remove('dark')
  try {
    localStorage.removeItem('mj_theme')
  } catch {
    /* ignore */
  }
})

describe('Navbar (Hallmark shell)', () => {
  it('shows both auth CTAs when anonymous', () => {
    mockAuth.mockReturnValue({ user: null, isTeacher: false, isAdmin: false })
    renderNavbar()
    const login = screen.getByRole('link', { name: str.login })
    const signup = screen.getByRole('link', { name: str.signup })
    expect(login).toHaveAttribute('href', '/login')
    expect(signup).toHaveAttribute('href', '/signup')
    // Preview classes carry the nowrap/padding rules in index.css.
    expect(login.className).toMatch(/btn-primary/)
    expect(signup.className).toMatch(/nav-outline/)
  })

  it('brand lockup: transparent logo vector + مجلس + Latin MAJLIS line', () => {
    mockAuth.mockReturnValue({ user: null, isTeacher: false, isAdmin: false })
    const { container } = renderNavbar()
    expect(screen.getByText(str.appNameLatin)).toBeInTheDocument()
    const mark = container.querySelector('.brand__mark') as HTMLImageElement | null
    expect(mark).not.toBeNull()
    expect(mark?.getAttribute('src')).toContain('majlis-logo')
    expect(mark?.className).toContain('brand__mark')
  })

  it('theme toggle sits in the header utility slot with a stable class', () => {
    mockAuth.mockReturnValue({ user: null, isTeacher: false, isAdmin: false })
    renderNavbar()
    const toggle = screen.getByRole('button', { name: 'تبديل المظهر' })
    expect(toggle.className).toContain('theme-toggle')
    expect(toggle).toHaveAttribute('aria-pressed', 'false')
    expect(toggle).toHaveTextContent(str.night)
  })

  it('all theme toggles stay in sync through the html class + persistence', async () => {
    mockAuth.mockReturnValue({ user: null, isTeacher: false, isAdmin: false })
    render(
      <MemoryRouter>
        <Navbar />
        <ThemeToggle />
      </MemoryRouter>,
    )
    const toggles = screen.getAllByRole('button', { name: 'تبديل المظهر' })
    expect(toggles).toHaveLength(2)

    fireEvent.click(toggles[0])
    await act(async () => {})
    expect(document.documentElement.classList.contains('dark')).toBe(true)
    await waitFor(() => expect(toggles[1]).toHaveAttribute('aria-pressed', 'true'))
    expect(toggles[0]).toHaveTextContent(str.day)
    expect(toggles[1]).toHaveTextContent(str.day)
    expect(localStorage.getItem('mj_theme')).toBe('dark')

    fireEvent.click(toggles[1])
    await act(async () => {})
    await waitFor(() => expect(toggles[0]).toHaveAttribute('aria-pressed', 'false'))
    expect(document.documentElement.classList.contains('dark')).toBe(false)
    expect(localStorage.getItem('mj_theme')).toBe('light')
  })

  it('teacher menu: bar shows حسابي once, dropdown never repeats it', () => {
    mockAuth.mockReturnValue({
      user: { email: 't@example.com', role: 'teacher' },
      isTeacher: true,
      isAdmin: false,
    })
    renderNavbar()
    expect(screen.getByRole('link', { name: 'حسابي' })).toHaveAttribute('href', '/account')
    expect(screen.getByRole('link', { name: str.teacher })).toHaveAttribute('href', '/teach')
    expect(screen.getAllByRole('link', { name: 'حسابي' })).toHaveLength(1)

    fireEvent.click(screen.getByRole('button', { name: str.menu }))
    // The open menu has teacher + admin links only — never a second حسابي.
    expect(screen.getAllByRole('link', { name: 'حسابي' })).toHaveLength(1)
  })

  it('student has no hamburger: nothing to open', () => {
    mockAuth.mockReturnValue({
      user: { email: 's@example.com', role: 'student' },
      isTeacher: false,
      isAdmin: false,
    })
    renderNavbar()
    expect(screen.getByRole('link', { name: 'حسابي' })).toHaveAttribute('href', '/account')
    expect(screen.queryByRole('button', { name: str.menu })).not.toBeInTheDocument()
  })
})
