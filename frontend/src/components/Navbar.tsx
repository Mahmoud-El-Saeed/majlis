import { useState } from 'react'
import { Link, NavLink } from 'react-router-dom'
import { useAuth } from '../features/auth/AuthContext'
import { useLang } from '../features/lang/lang'
import { accountNavLabel } from '../pages/Account'
import { str } from '../i18n'
import { BrandLockup } from './Brand'
import { ThemeToggle } from './ThemeToggle'

export function Navbar() {
  // Hallmark shell: sticky masthead with the brand lockup, navigation, and
  // the theme toggle in the header utility slot. The account page keeps
  // its own appearance control; every toggle mirrors the same <html>
  // class, so they never disagree.
  const { user, isTeacher, isAdmin } = useAuth()
  const { lang } = useLang()
  const [menuOpen, setMenuOpen] = useState(false)

  const linkCls = ({ isActive }: { isActive: boolean }) =>
    `nav-link transition-ui clickable${isActive ? ' is-active' : ''}`

  // Collapse secondary links into a menu on small screens so the header
  // stays orderly (brand + toggle above the wrapped navigation row).
  // A student has no secondary links, so there is no hamburger for them —
  // opening an empty menu only confused the bar.
  const hasSecondary = Boolean(isTeacher || isAdmin)
  const secondaryLinks = (
    <>
      {(isTeacher || isAdmin) && (
        <NavLink to="/teach" className={linkCls}>
          {str.teacher}
        </NavLink>
      )}
      {isAdmin && (
        <NavLink to="/admin" className={linkCls}>
          {str.admin}
        </NavLink>
      )}
    </>
  )

  return (
    <header className="site-header">
      <div className="site-header__inner">
        <Link to="/" className="brand" aria-label="مجلس الرئيسية">
          <BrandLockup />
        </Link>
        <nav className="site-nav" aria-label="التنقل">
          {user ? (
            <>
              <NavLink to="/dashboard" className={linkCls}>
                {str.myCourses}
              </NavLink>
              <span className="hidden sm:contents">{secondaryLinks}</span>
              <NavLink to="/account" className={linkCls}>
                {accountNavLabel(lang)}
              </NavLink>
              {hasSecondary && (
                <span className="sm:hidden">
                  <button
                    type="button"
                    onClick={() => setMenuOpen((o) => !o)}
                    aria-expanded={menuOpen}
                    aria-label={str.menu}
                    className="transition-ui clickable flex h-9 w-9 items-center justify-center rounded-lg border"
                    style={{ borderColor: 'var(--color-field)' }}
                  >
                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" aria-hidden="true">
                      <path d="M4 6h16" />
                      <path d="M4 12h16" />
                      <path d="M4 18h16" />
                    </svg>
                  </button>
                </span>
              )}
            </>
          ) : (
            <>
              <Link to="/login" className="btn-primary transition-ui">
                {str.login}
              </Link>
              <Link to="/signup" className="nav-outline transition-ui clickable">
                {str.signup}
              </Link>
            </>
          )}
        </nav>
        <ThemeToggle />
      </div>
      {user && hasSecondary && menuOpen && (
        <div className="nav-menu sm:hidden">
          <span onClick={() => setMenuOpen(false)} className="contents">
            {secondaryLinks}
          </span>
        </div>
      )}
    </header>
  )
}
