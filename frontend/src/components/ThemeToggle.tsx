import { useEffect, useState } from 'react'
import { str } from '../i18n'

export function ThemeToggle({ labels }: { labels?: { dark: string; light: string } } = {}) {
  // The pre-paint script in index.html already applied the stored/OS theme
  // to <html>, so the toggle just mirrors the DOM and persists on change —
  // no load effect (the old load-vs-save race reset the theme on refresh).
  const [dark, setDark] = useState(() => document.documentElement.classList.contains('dark'))

  // Hallmark shell: the toggle now lives in the header utility slot while
  // the account page keeps its own appearance control, so every instance
  // mirrors the <html> class instead of only its local state — clicking
  // one flips them all and the fixed-width pill never shifts layout.
  useEffect(() => {
    const root = document.documentElement
    const sync = () => setDark(root.classList.contains('dark'))
    sync()
    const observer = new MutationObserver(sync)
    observer.observe(root, { attributes: true, attributeFilter: ['class'] })
    return () => observer.disconnect()
  }, [])

  useEffect(() => {
    document.documentElement.classList.toggle('dark', dark)
    try {
      localStorage.setItem('mj_theme', dark ? 'dark' : 'light')
    } catch {
      /* ignore */
    }
  }, [dark])

  return (
    <button
      type="button"
      onClick={() => setDark((d) => !d)}
      className="theme-toggle transition-ui clickable"
      aria-pressed={dark}
      aria-label="تبديل المظهر"
    >
      {dark ? (labels?.light ?? str.day) : (labels?.dark ?? str.night)}
    </button>
  )
}
