import { expect, test, type Page } from '@playwright/test'
import { json } from './support/http'

// Hallmark ticket 01 browser checks: the sticky masthead (brand lockup +
// utility-slot theme toggle above the navigation on small screens), the
// single-column auth cards, and the opposite-side password pill — at
// phone, tablet, and desktop widths, with no horizontal overflow and no
// console errors. The API is mocked anon (no backend needed).

async function installAnonApi(page: Page): Promise<void> {
  await page.route('**/api/v1/**', async (route) => {
    if (route.request().method() === 'OPTIONS') return json(route, null, 204)
    return json(route, { detail: 'Unauthorized' }, 401)
  })
}

async function expectNoHorizontalScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  expect(overflow).toBeLessThanOrEqual(0)
}

for (const width of [375, 768, 1440]) {
  test(`auth surfaces at ${width}px: brand lockup, single card, no overflow or console errors`, async ({
    page,
  }) => {
    const errors: string[] = []
    page.on('console', (msg) => {
      // The mocked anon /auth/me probe answers 401, which Chromium logs as
      // a resource error; that expected probe is not an app console error.
      if (msg.type() === 'error' && !msg.location().url.includes('/api/v1/auth/me')) {
        errors.push(msg.text())
      }
    })
    page.on('pageerror', (err) => errors.push(String(err)))
    page.on('requestfailed', (req) => {
      if (req.url().includes('majlis-logo')) errors.push(`logo request failed: ${req.url()}`)
    })

    await installAnonApi(page)
    await page.setViewportSize({ width, height: 900 })

    for (const path of ['/login', '/signup', '/reset', '/verify', '/invite']) {
      await page.goto(path)
      await expect(page.locator('.auth-card')).toBeVisible()
      await expect(page.locator('.auth-head, .auth-frame')).toHaveCount(0)

      const mark = page.locator('.brand__mark').first()
      await expect(mark).toBeVisible()
      expect(await mark.getAttribute('src')).toContain('majlis-logo')
      await expect(page.getByText('MAJLIS', { exact: true }).first()).toBeVisible()

      await expectNoHorizontalScroll(page)

      if (path === '/signup') {
        const note = page.locator('.auth-note')
        await expect(note).toBeVisible()
        const cardBox = await page.locator('.auth-card').boundingBox()
        const noteBox = await note.boundingBox()
        expect(cardBox).not.toBeNull()
        expect(noteBox).not.toBeNull()
        // The note sits below the card, separated from it.
        expect((noteBox?.y ?? 0)).toBeGreaterThan((cardBox?.y ?? 0) + (cardBox?.height ?? 0))
      } else {
        await expect(page.locator('.auth-note')).toHaveCount(0)
      }
    }

    expect(errors).toEqual([])
  })
}

test('theme toggle: stable width in both themes, persists to localStorage', async ({ page }) => {
  await installAnonApi(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/login')

  const toggle = page.getByRole('button', { name: 'تبديل المظهر' })
  await expect(toggle).toBeVisible()
  const before = await toggle.boundingBox()
  expect(before).not.toBeNull()

  await toggle.click()
  await expect(page.locator('html')).toHaveClass(/dark/)
  await expect(toggle).toHaveAttribute('aria-pressed', 'true')
  const afterDark = await toggle.boundingBox()
  expect(Math.abs((afterDark?.width ?? 0) - (before?.width ?? 0))).toBeLessThanOrEqual(1)
  await expect
    .poll(async () => page.evaluate(() => localStorage.getItem('mj_theme')))
    .toBe('dark')

  await toggle.click()
  await expect(page.locator('html')).not.toHaveClass(/dark/)
  const afterLight = await toggle.boundingBox()
  expect(Math.abs((afterLight?.width ?? 0) - (before?.width ?? 0))).toBeLessThanOrEqual(1)
  await expectNoHorizontalScroll(page)
})

test('password pill sits opposite the LTR input start and toggles with aria state', async ({
  page,
}) => {
  await installAnonApi(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/login')

  const input = page.getByLabel('كلمة المرور', { exact: true })
  const pill = page.getByRole('button', { name: 'إظهار كلمة المرور' })
  await expect(pill).toBeVisible()

  const inputBox = await input.boundingBox()
  const pillBox = await pill.boundingBox()
  expect(inputBox).not.toBeNull()
  expect(pillBox).not.toBeNull()
  const inputCenter = (inputBox?.x ?? 0) + (inputBox?.width ?? 0) / 2
  const pillCenter = (pillBox?.x ?? 0) + (pillBox?.width ?? 0) / 2
  // RTL page, LTR field: the pill is on the right half, opposite text start.
  expect(pillCenter).toBeGreaterThan(inputCenter)

  await pill.click()
  await expect(input).toHaveAttribute('type', 'text')
  await expect(page.getByRole('button', { name: 'إخفاء كلمة المرور' })).toHaveAttribute(
    'aria-pressed',
    'true',
  )
})

test('small-screen header: brand + theme toggle above the navigation row', async ({ page }) => {
  await installAnonApi(page)
  await page.setViewportSize({ width: 375, height: 800 })
  await page.goto('/login')

  const brand = await page.locator('.brand').first().boundingBox()
  const toggle = await page.getByRole('button', { name: 'تبديل المظهر' }).boundingBox()
  const nav = await page.locator('.site-nav').boundingBox()
  expect(brand).not.toBeNull()
  expect(toggle).not.toBeNull()
  expect(nav).not.toBeNull()

  const brandCenterY = (brand?.y ?? 0) + (brand?.height ?? 0) / 2
  const toggleCenterY = (toggle?.y ?? 0) + (toggle?.height ?? 0) / 2
  expect(Math.abs(brandCenterY - toggleCenterY)).toBeLessThan(12)
  expect(nav?.y ?? 0).toBeGreaterThan((brand?.y ?? 0) + (brand?.height ?? 0) - 8)
  await expectNoHorizontalScroll(page)
})
