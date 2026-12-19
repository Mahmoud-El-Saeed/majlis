import { useEffect, useRef, type CSSProperties, type RefObject } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useAuth } from '../features/auth/AuthContext'
import { str } from '../i18n'
import { BrandLockup } from '../components/Brand'
import majlisLogo from '../assets/majlis-logo.svg'

// Hallmark ticket 02: the approved landing (redesign-preview/after/landing.html)
// ported to React — preview copy via i18n, ornate brand plate, and the
// scroll-linked motion (staggered reveals, lerped parallax, progress line)
// driven by the hook below. Reduced motion (or no IntersectionObserver)
// reveals everything immediately and never hides content.
function useLandingMotion(rootRef: RefObject<HTMLElement | null>) {
  useEffect(() => {
    const root = rootRef.current
    if (!root) return
    const items = Array.from(root.querySelectorAll<HTMLElement>('.reveal'))
    const reduced =
      typeof window.matchMedia === 'function' &&
      window.matchMedia('(prefers-reduced-motion: reduce)').matches

    let observer: IntersectionObserver | null = null
    if (reduced || typeof window.IntersectionObserver !== 'function') {
      items.forEach((el) => el.classList.add('is-visible'))
    } else {
      observer = new IntersectionObserver(
        (entries) => {
          entries.forEach((entry) => {
            // Jumped-past elements (anchor navigation, scrollbar drags) never
            // intersect — reveal anything already above the viewport too, or
            // real content would stay invisible forever.
            if (entry.isIntersecting || entry.boundingClientRect.top < 0) {
              entry.target.classList.add('is-visible')
              observer?.unobserve(entry.target)
            }
          })
        },
        { threshold: 0.08, rootMargin: '0px 0px -4% 0px' },
      )
      items.forEach((el) => observer?.observe(el))
    }
    if (reduced) {
      return () => observer?.disconnect()
    }

    // Smooth scroll-linked parallax (lerped each frame, not raw scroll jumps)
    const clamp = (v: number, a: number, b: number) => Math.max(a, Math.min(b, v))
    const parallax = Array.from(root.querySelectorAll<HTMLElement>('[data-parallax]')).map((el) => ({
      el,
      speed: parseFloat(el.getAttribute('data-parallax') ?? '') || 0,
      current: 0,
      target: 0,
    }))
    const ornaments = Array.from(root.querySelectorAll<HTMLElement>('.ornament')).map((el) => ({
      el,
      mark: el.querySelector<HTMLElement>('.ornament__mark'),
      current: 0,
      target: 0,
    }))
    let raf: number | null = null

    const computeTargets = () => {
      const vh = window.innerHeight || 1
      const sy = window.scrollY || 0
      const maxScroll = Math.max(1, document.documentElement.scrollHeight - vh)
      document.documentElement.style.setProperty('--scroll-progress', clamp(sy / maxScroll, 0, 1).toFixed(4))
      document.documentElement.style.setProperty('--bg-shift', (-sy * 0.07).toFixed(2) + 'px')
      parallax.forEach((item) => {
        const r = item.el.getBoundingClientRect()
        const offset = (r.top + r.height / 2 - vh / 2) / vh
        item.target = -offset * item.speed * 180
      })
      ornaments.forEach((item) => {
        const r = item.el.getBoundingClientRect()
        const offset = (r.top + r.height / 2 - vh / 2) / vh
        item.target = -offset * 24
      })
      // Anchor jumps / scrollbar drags skip elements without ever intersecting
      // them (false → false fires no observer entry) — reveal anything the
      // viewport has already passed so content can never stay invisible.
      items.forEach((el) => {
        if (!el.classList.contains('is-visible') && el.getBoundingClientRect().top < vh) {
          el.classList.add('is-visible')
        }
      })
    }

    const tick = () => {
      let active = false
      parallax.forEach((item) => {
        item.current += (item.target - item.current) * 0.11
        if (Math.abs(item.target - item.current) > 0.04) active = true
        item.el.style.transform = 'translate3d(0,' + item.current.toFixed(2) + 'px,0)'
      })
      ornaments.forEach((item) => {
        item.current += (item.target - item.current) * 0.11
        if (Math.abs(item.target - item.current) > 0.04) active = true
        item.el.style.setProperty('--ornament-y', item.current.toFixed(2) + 'px')
        if (item.mark) item.mark.style.setProperty('--ornament-rot', (item.current * 1.15).toFixed(2) + 'deg')
      })
      raf = active ? requestAnimationFrame(tick) : null
    }

    const onScroll = () => {
      computeTargets()
      if (raf === null) raf = requestAnimationFrame(tick)
    }

    window.addEventListener('scroll', onScroll, { passive: true })
    window.addEventListener('resize', onScroll)
    computeTargets()
    raf = requestAnimationFrame(tick)

    return () => {
      observer?.disconnect()
      window.removeEventListener('scroll', onScroll)
      window.removeEventListener('resize', onScroll)
      if (raf !== null) cancelAnimationFrame(raf)
      document.documentElement.style.removeProperty('--scroll-progress')
      document.documentElement.style.removeProperty('--bg-shift')
    }
  }, [rootRef])
}

const revealDelay = (ms: number): CSSProperties =>
  ({ '--reveal-delay': `${ms}ms` }) as CSSProperties

function Ornament({ style }: { style?: CSSProperties }) {
  return (
    <div className="ornament" aria-hidden="true" style={style}>
      <span className="ornament__mark" />
    </div>
  )
}

// Hero and CTA share one action pair; only the anonymous labels differ
// (hero: create-your-circle + how; CTA: new account + log in).
function LandingActions({ mode }: { mode: 'hero' | 'cta' }) {
  const { user, loading } = useAuth()
  if (loading) return null
  const secondaryStyle: CSSProperties = { minHeight: '3rem', paddingInline: '24px', fontWeight: 700 }
  return (
    <div className="hero__actions">
      {user ? (
        <>
          <Link to="/dashboard" className="btn-primary btn-lg transition-ui">
            {str.goToDashboard}
          </Link>
          <a href="#how" className="nav-outline transition-ui" style={secondaryStyle}>
            {str.landingHowItWorks}
          </a>
        </>
      ) : mode === 'hero' ? (
        <>
          <Link to="/signup" className="btn-primary btn-lg transition-ui">
            {str.landingCreateCircle}
          </Link>
          <a href="#how" className="nav-outline transition-ui" style={secondaryStyle}>
            {str.landingHowItWorks}
          </a>
        </>
      ) : (
        <>
          <Link to="/signup" className="btn-primary btn-lg transition-ui">
            {str.landingCtaSignup}
          </Link>
          <Link to="/login" className="nav-outline transition-ui" style={secondaryStyle}>
            {str.landingCtaLogin}
          </Link>
        </>
      )}
    </div>
  )
}

const features = [
  { title: str.landingFeature1Title, body: str.landingFeature1Body },
  { title: str.landingFeature2Title, body: str.landingFeature2Body },
  { title: str.landingFeature3Title, body: str.landingFeature3Body },
  { title: str.landingFeature4Title, body: str.landingFeature4Body },
]

const steps = [
  { title: str.landingStep1Title, body: str.landingStep1Body },
  { title: str.landingStep2Title, body: str.landingStep2Body },
  { title: str.landingStep3Title, body: str.landingStep3Body },
]

const sheikhItems = [str.landingSheikhItem1, str.landingSheikhItem2, str.landingSheikhItem3, str.landingSheikhItem4]
const studentItems = [str.landingStudentItem1, str.landingStudentItem2, str.landingStudentItem3, str.landingStudentItem4]

export function HomePage() {
  const rootRef = useRef<HTMLElement | null>(null)
  useLandingMotion(rootRef)

  return (
    <>
      <div className="scroll-progress" aria-hidden="true" />
      <main ref={rootRef}>
        <section className="hero hero--landing" aria-labelledby="landing-title">
          <div className="hero__inner">
            <div className="hero__copy reveal">
              <span className="eyebrow">{str.landingEyebrow}</span>
              <h1 className="hero__title" id="landing-title">
                {str.landingTitle}
              </h1>
              <p className="hero__lede">{str.landingLede}</p>
              <LandingActions mode="hero" />
              <div className="hero__note" aria-label={str.landingQuickNote}>
                <span className="pill">{str.landingPillCircle}</span>
                <span className="pill">{str.landingPillApproval}</span>
                <span className="pill">{str.landingPillContent}</span>
              </div>
            </div>
            <figure className="hero__visual brand-plate ornate-corners reveal" style={revealDelay(140)}>
              <div className="brand-plate__arch" data-parallax={0.07}>
                <img src={majlisLogo} alt={str.majlisLogoAlt} width={230} height={230} />
              </div>
              <figcaption className="brand-plate__caption" data-parallax={0.03}>
                {str.landingPlateCaption}
              </figcaption>
            </figure>
          </div>
        </section>

        <Ornament />

        <section className="landing-section" id="features" aria-labelledby="features-title">
          <div className="landing-section__inner">
            <div className="landing-section__head reveal">
              <span className="eyebrow">{str.landingFeaturesEyebrow}</span>
              <h2 id="features-title">{str.landingFeaturesTitle}</h2>
              <p>{str.landingFeaturesLede}</p>
            </div>
            <div className="feature-grid">
              {features.map((f, i) => (
                <article key={f.title} className="feature-card reveal" style={i > 0 ? revealDelay(i * 90) : undefined}>
                  <span className="feature-card__num" aria-hidden="true" data-parallax={0.05}>
                    {i + 1}
                  </span>
                  <div>
                    <h3>{f.title}</h3>
                    <p>{f.body}</p>
                  </div>
                </article>
              ))}
            </div>
          </div>
        </section>

        <Ornament />

        <section className="landing-section landing-section--tint" id="how" aria-labelledby="how-title">
          <div className="landing-section__inner">
            <div className="landing-section__head reveal">
              <span className="eyebrow">{str.landingHowEyebrow}</span>
              <h2 id="how-title">{str.landingHowTitle}</h2>
            </div>
            <div className="steps-grid">
              {steps.map((s, i) => (
                <article key={s.title} className="step-card reveal" style={i > 0 ? revealDelay(i * 90) : undefined}>
                  <div className="step-card__num" aria-hidden="true" data-parallax={0.05}>
                    {i + 1}
                  </div>
                  <h3>{s.title}</h3>
                  <p>{s.body}</p>
                </article>
              ))}
            </div>
          </div>
        </section>

        <section className="landing-section" aria-labelledby="audience-title">
          <div className="landing-section__inner">
            <div className="landing-section__head reveal">
              <span className="eyebrow">{str.landingAudienceEyebrow}</span>
              <h2 id="audience-title">{str.landingAudienceTitle}</h2>
            </div>
            <div className="audience-grid">
              <article className="audience-card reveal">
                <h3>{str.landingForSheikh}</h3>
                <p>{str.landingForSheikhLede}</p>
                <ul className="check-list">
                  {sheikhItems.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </article>
              <article className="audience-card reveal" style={revealDelay(90)}>
                <h3>{str.landingForStudent}</h3>
                <p>{str.landingForStudentLede}</p>
                <ul className="check-list">
                  {studentItems.map((item) => (
                    <li key={item}>{item}</li>
                  ))}
                </ul>
              </article>
            </div>
          </div>
        </section>

        <section className="landing-cta" aria-labelledby="cta-title">
          <div className="landing-section__inner reveal">
            <Ornament style={{ marginTop: 0 }} />
            <h2 id="cta-title">{str.landingCtaTitle}</h2>
            <p>{str.landingCtaBody}</p>
            <LandingActions mode="cta" />
          </div>
        </section>
      </main>
    </>
  )
}

export function NotFoundPage() {
  const nav = useNavigate()
  const { user } = useAuth()
  return (
    <main className="mx-auto max-w-md px-4 pt-10 text-center">
      <h1 className="font-heading text-3xl font-bold">404</h1>
      <p className="muted-t mt-2">{str.notFound}</p>
      <div className="mt-4 flex justify-center gap-2">
        <button
          type="button"
          onClick={() => nav(-1)}
          className="transition-ui clickable rounded-xl border px-6 py-2"
          style={{ borderColor: 'var(--border)' }}
        >
          رجوع
        </button>
        {user ? (
          <Link to="/dashboard" className="btn-primary transition-ui rounded-xl px-6 py-2">
            لوحتي
          </Link>
        ) : (
          <Link to="/" className="btn-primary transition-ui rounded-xl px-6 py-2">
            الرئيسية
          </Link>
        )}
      </div>
    </main>
  )
}

export function Footer() {
  return (
    <footer className="site-footer" aria-label="التذييل">
      <div className="site-footer__inner">
        <div>
          <Link to="/" className="brand" aria-label="مجلس الرئيسية">
            <BrandLockup />
          </Link>
          <p className="site-footer__line">حلقة خاصة · عربية أولًا</p>
        </div>
      </div>
    </footer>
  )
}
