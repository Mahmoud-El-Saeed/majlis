import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { HomePage } from '../Home'
import { str } from '../../i18n'

const { mockAuth } = vi.hoisted(() => ({ mockAuth: vi.fn() }))

vi.mock('../../features/auth/AuthContext', () => ({
  useAuth: () => mockAuth(),
}))

function renderHome() {
  return render(
    <MemoryRouter>
      <HomePage />
    </MemoryRouter>,
  )
}

afterEach(() => {
  vi.unstubAllGlobals()
})

describe('landing (ticket 02 preview copy)', () => {
  it('presents the private circle, join-by-code approval, lessons, exams and Q&A', () => {
    mockAuth.mockReturnValue({ user: null, loading: false })
    renderHome()
    // Hero: title / lede / pills.
    expect(screen.getByRole('heading', { name: str.landingTitle })).toBeInTheDocument()
    expect(screen.getByText(str.landingLede)).toBeInTheDocument()
    for (const pill of [str.landingPillCircle, str.landingPillApproval, str.landingPillContent]) {
      expect(screen.getByText(pill)).toBeInTheDocument()
    }
    // Brand plate with the real logo + caption.
    expect(screen.getByAltText('شعار مجلس')).toBeInTheDocument()
    expect(screen.getByText(str.landingPlateCaption)).toBeInTheDocument()
    // Features, steps, audience, CTA.
    expect(screen.getByRole('heading', { name: str.landingFeaturesTitle })).toBeInTheDocument()
    expect(screen.getByText(str.landingFeature1Title)).toBeInTheDocument()
    expect(screen.getByText(str.landingFeature1Body)).toBeInTheDocument()
    expect(screen.getByText(str.landingFeature2Title)).toBeInTheDocument()
    expect(screen.getByText(str.landingFeature3Title)).toBeInTheDocument()
    expect(screen.getByText(str.landingFeature4Title)).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: str.landingHowTitle })).toBeInTheDocument()
    expect(screen.getByText(str.landingStep1Title)).toBeInTheDocument()
    expect(screen.getByText(str.landingStep2Title)).toBeInTheDocument()
    expect(screen.getByText(str.landingStep3Title)).toBeInTheDocument()
    expect(screen.getByText(str.landingAudienceTitle)).toBeInTheDocument()
    expect(screen.getByText(str.landingForSheikh)).toBeInTheDocument()
    expect(screen.getByText(str.landingSheikhItem1)).toBeInTheDocument()
    expect(screen.getByText(str.landingForStudent)).toBeInTheDocument()
    expect(screen.getByText(str.landingStudentItem4)).toBeInTheDocument()
    expect(screen.getByRole('heading', { name: str.landingCtaTitle })).toBeInTheDocument()
  })

  it('anonymous visitors are asked to create a circle or log in', () => {
    mockAuth.mockReturnValue({ user: null, loading: false })
    renderHome()
    expect(screen.getByRole('link', { name: str.landingCreateCircle })).toHaveAttribute(
      'href',
      '/signup',
    )
    expect(screen.getByRole('link', { name: str.landingHowItWorks })).toHaveAttribute('href', '#how')
    expect(screen.getAllByRole('link', { name: str.landingCtaSignup })[0]).toHaveAttribute(
      'href',
      '/signup',
    )
    expect(screen.getByRole('link', { name: str.landingCtaLogin })).toHaveAttribute('href', '/login')
  })

  it('signed-in users go straight to the dashboard — no auth prompts', () => {
    mockAuth.mockReturnValue({
      user: { email: 's@example.com', role: 'student' },
      loading: false,
    })
    renderHome()
    expect(screen.getAllByRole('link', { name: str.goToDashboard }).length).toBeGreaterThan(0)
    for (const name of [
      str.signup,
      str.login,
      str.landingCreateCircle,
      str.landingCtaSignup,
      str.landingCtaLogin,
    ]) {
      expect(screen.queryByRole('link', { name })).not.toBeInTheDocument()
    }
  })

  it('while auth loads, no auth CTA flashes', () => {
    mockAuth.mockReturnValue({ user: null, loading: true })
    renderHome()
    expect(screen.queryByRole('link', { name: str.landingCreateCircle })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: str.landingCtaSignup })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: str.landingCtaLogin })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: str.goToDashboard })).not.toBeInTheDocument()
  })
})

describe('landing scroll motion (ticket 02)', () => {
  it('reveals are visible without IntersectionObserver and parallax/progress hooks exist', () => {
    vi.stubGlobal('IntersectionObserver', undefined)
    mockAuth.mockReturnValue({ user: null, loading: false })
    const { container } = renderHome()

    const reveals = container.querySelectorAll('.reveal')
    expect(reveals.length).toBeGreaterThan(0)
    reveals.forEach((el) => expect(el).toHaveClass('is-visible'))

    expect(container.querySelector('.scroll-progress')).not.toBeNull()
    expect(container.querySelectorAll('[data-parallax]').length).toBeGreaterThan(0)
    expect(container.querySelector('.brand-plate')).not.toBeNull()
  })

  it('reduced-motion CSS shows reveals statically and hides the progress line', () => {
    const css = readFileSync(join(process.cwd(), 'src/index.css'), 'utf8')
    const block = css.slice(css.indexOf('Landing scroll motion'))
    expect(block.length).toBeGreaterThan(0)
    expect(block).toMatch(/\.scroll-progress\s*\{[^}]*position:\s*fixed/)
    const guardIndex = block.indexOf('@media (prefers-reduced-motion: reduce)')
    expect(guardIndex).toBeGreaterThan(-1)
    const guard = block.slice(guardIndex)
    expect(guard).toMatch(/\.reveal\s*\{[^}]*opacity:\s*1/)
    expect(guard).toMatch(/\.scroll-progress\s*\{\s*display:\s*none/)
    expect(guard).toMatch(/\[data-parallax\]\s*\{\s*transform:\s*none/)
  })
})
