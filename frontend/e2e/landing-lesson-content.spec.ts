import { expect, test, type Page, type Route } from '@playwright/test'
import { CORS_HEADERS, installAnonApi, json } from './support/http'
import { silentWav } from './support/media'

// Hallmark ticket 02 browser checks: the preview landing (copy, brand plate,
// staggered reveals, parallax progress line, reduced-motion static mode),
// the restored arch/cassette lesson player with attachment cards, and the
// content surfaces (dashboard search + join dialog, course tabs + attempts
// link) — at phone/tablet/desktop widths with no overflow or console errors.
// The API is mocked with the exact shapes the backend sends.

const LESSON = {
  id: 'L1',
  course_id: 'C1',
  title: 'الدرس الأول: باب المياه',
  description: 'مقدمة وأقسام المياه',
  lesson_date: null,
  pages_from: 12,
  pages_to: 28,
  media_type: 'audio',
  status: 'ready',
  transcription_status: 'ready',
  transcription_error: null,
  captions_version: 1,
  attachment_count: 1,
  audio_key: 'courses/C1/lessons/L1/audio.mp3',
  transcript_voice: 'المياه تنقسم إلى طهور وطاهر ونجس.',
  transcript_raw: 'المياه تنقسم إلى طهور وطاهر ونجس.',
  transcript_book: '',
  can_manage: false,
  created_at: '2026-01-01T00:00:00Z',
}

const VTT =
  'WEBVTT\n\n00:00:00.000 --> 00:00:01.500\nالمياه تنقسم إلى طهور وطاهر ونجس.\n\n00:00:02.000 --> 00:00:03.500\nثاني\n'


async function installStudentApi(page: Page, capture: { joinBody?: unknown } = {}): Promise<void> {
  await page.route('https://media.test/**', (route) =>
    route.fulfill({ status: 200, contentType: 'audio/wav', body: silentWav(30) }),
  )
  await page.addInitScript(() => localStorage.setItem('mj_access', 'e2e-token'))
  await page.route('**/api/v1/**', async (route: Route) => {
    const request = route.request()
    const method = request.method()
    const path = new URL(request.url()).pathname.replace(/^.*\/api\/v1/, '') || '/'
    if (method === 'OPTIONS') return json(route, null, 204)

    if (path === '/auth/me') {
      return json(route, {
        id: 'S1',
        email: 'student@example.com',
        full_name: 'طالب',
        role: 'student',
        is_verified: true,
      })
    }
    if (path === '/dashboard') {
      return json(route, {
        items: [
          {
            course: { id: 'C1', title: 'شرح كتاب الطهارة', book_title: 'كتاب الطهارة' },
            enrollment_status: 'approved',
            enrollment: null,
            lesson_count: 3,
            ready_count: 2,
          },
          {
            course: { id: 'C2', title: 'تفسير سورة الفاتحة', book_title: null },
            enrollment_status: 'approved',
            enrollment: null,
            lesson_count: 4,
            ready_count: 1,
          },
        ],
      })
    }
    if (path === '/enrollments/join' && method === 'POST') {
      capture.joinBody = request.postDataJSON()
      return json(route, { id: 'E9', status: 'pending' }, 201)
    }
    if (path === '/courses/C1') return json(route, { id: 'C1', title: 'شرح كتاب الطهارة', book_title: 'كتاب الطهارة' })
    if (path === '/courses/C1/my-enrollment') {
      return json(route, { id: 'E1', course_id: 'C1', course_title: 'شرح كتاب الطهارة', status: 'approved' })
    }
    if (path === '/courses/C1/lessons') {
      return json(route, [
        { id: 'L1', course_id: 'C1', title: 'الدرس الأول: باب المياه', description: 'مقدمة وأقسام المياه', status: 'ready', position: 0, pages_from: 12, pages_to: 28 },
        { id: 'L2', course_id: 'C1', title: 'الدرس الثاني: أحكام النجاسة', description: 'أنواع النجاسات', status: 'processing', position: 1, pages_from: 29, pages_to: 44 },
      ])
    }
    if (path === '/courses/C1/student-exams') {
      return json(route, [
        {
          id: 'E1',
          course_id: 'C1',
          lesson_id: 'L1',
          title: 'اختبار باب المياه',
          attempts_limit: 2,
          duration_minutes: 30,
          pass_score: 50,
          show_result: 'immediate',
          attempts_used: 0,
          attempts_left: 2,
          window_status: 'open',
          has_in_progress: false,
          last_score: null,
          questions_count: 3,
        },
      ])
    }
    if (path === '/courses/C1/attachments') return json(route, [])
    if (path === '/lessons/L1') return json(route, LESSON)
    if (path === '/lessons/L1/play') {
      return json(route, { playback_url: 'https://media.test/audio.wav', expires_in: 3600 })
    }
    if (path === '/lessons/L1/captions.vtt') {
      return route.fulfill({ status: 200, contentType: 'text/vtt', headers: { ...CORS_HEADERS }, body: VTT })
    }
    if (path === '/courses/C1/lessons/L1/attachments') {
      return json(route, [{ id: 'A1', lesson_id: 'L1', title: 'متن الدرس', has_file: true }])
    }
    return json(route, { detail: 'Not found.' }, 404)
  })
}

async function expectNoHorizontalScroll(page: Page): Promise<void> {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - window.innerWidth)
  expect(overflow).toBeLessThanOrEqual(0)
}

function collectConsoleErrors(page: Page): string[] {
  const errors: string[] = []
  page.on('console', (msg) => {
    // The mocked anon /auth/me probe answers 401, logged as a resource error.
    if (msg.type() === 'error' && !msg.location().url.includes('/api/v1/auth/me')) {
      errors.push(msg.text())
    }
  })
  page.on('pageerror', (err) => errors.push(String(err)))
  return errors
}

for (const width of [375, 768, 1440]) {
  test(`landing at ${width}px: preview copy, reveals, progress, no overflow`, async ({ page }) => {
    const errors = collectConsoleErrors(page)
    await installAnonApi(page)
    await page.setViewportSize({ width, height: 900 })
    await page.goto('/')

    await expect(page.getByRole('heading', { name: 'حلقتك العلمية بين الشيخ وطلابه، منظمة في مكان واحد' })).toBeVisible()
    await expect(page.getByText('حلقة خاصة برمز الحلقة')).toBeVisible()
    await expect(page.locator('.brand-plate')).toBeVisible()
    await expect(page.locator('[data-parallax]').first()).toBeAttached()
    await expectNoHorizontalScroll(page)

    // Scroll through the page: every reveal becomes visible and the
    // progress custom property advances on <html>.
    await page.evaluate(() => window.scrollTo(0, document.body.scrollHeight))
    await expect
      .poll(
        async () =>
          page.evaluate(
            () => document.querySelectorAll('.reveal:not(.is-visible)').length,
          ),
        { timeout: 8000 },
      )
      .toBe(0)
    const progress = await page.evaluate(() =>
      parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--scroll-progress') || '0'),
    )
    expect(progress).toBeGreaterThan(0)
    await expect(page.getByRole('heading', { name: 'كل ما تحتاجه الحلقة في مساحة واحدة مرتبطة' })).toBeVisible()
    await expect(page.getByRole('heading', { name: 'ابدأ حلقتك على مجلس' })).toBeVisible()
    await expectNoHorizontalScroll(page)
    expect(errors).toEqual([])
  })
}

test.describe('reduced motion', () => {
  test.use({ reducedMotion: 'reduce' })

  test('landing content is visible immediately, progress line hidden', async ({ page }) => {
    await installAnonApi(page)
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.goto('/')

    // Below-fold reveals are shown without any scrolling (no hidden content).
    await expect
      .poll(async () => page.locator('.reveal:not(.is-visible)').count(), { timeout: 5000 })
      .toBe(0)
    const progressDisplay = await page
      .locator('.scroll-progress')
      .evaluate((el) => getComputedStyle(el).display)
    expect(progressDisplay).toBe('none')
    await page.getByRole('heading', { name: 'ابدأ حلقتك على مجلس' }).scrollIntoViewIfNeeded()
    await expect(page.getByRole('heading', { name: 'ابدأ حلقتك على مجلس' })).toBeVisible()
  })
})

test('lesson page: arch cassette controls work, attachment card renders', async ({ page }) => {
  const errors = collectConsoleErrors(page)
  await installStudentApi(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/lessons/L1')

  await expect(page.locator('.lesson-arch')).toBeVisible()
  await expect(page.locator('.cassette')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'الدرس الأول: باب المياه' })).toBeVisible()
  await expect(page.locator('.attachment-card')).toBeVisible()
  await expect(page.locator('.attachment-card')).toContainText('متن الدرس')
  await expect(page.locator('.attachment-open')).toHaveText('فتح')

  // Play/pause flips its accessible label; speed/mute/volume exist and work.
  const playBtn = page.getByRole('button', { name: 'تشغيل' })
  await expect(playBtn).toBeVisible()
  await playBtn.click()
  await expect(page.getByRole('button', { name: 'إيقاف مؤقت' })).toBeVisible()
  await page.getByRole('button', { name: 'إيقاف مؤقت' }).click()
  await expect(page.getByRole('button', { name: 'تشغيل' })).toBeVisible()

  const speed = page.getByLabel('سرعة التشغيل')
  await speed.selectOption('1.5')
  const audioRate = await page.locator('audio').evaluate((el) => (el as HTMLAudioElement).playbackRate)
  expect(audioRate).toBe(1.5)

  const mute = page.getByRole('button', { name: 'كتم الصوت' })
  await mute.click()
  await expect(page.getByRole('button', { name: 'إلغاء الكتم' })).toHaveAttribute('aria-pressed', 'true')

  // Skip + seek move the progress; the caption cue follows.
  await page.locator('audio').evaluate((el) => {
    Object.defineProperty(el, 'currentTime', { value: 0.5, writable: true, configurable: true })
    el.dispatchEvent(new Event('timeupdate'))
  })
  await expect(page.getByTestId('caption-cue')).toContainText('المياه تنقسم إلى طهور وطاهر ونجس.')
  await page.getByRole('button', { name: 'تقدم 10 ثوانٍ' }).click()
  const afterSkip = await page.locator('audio').evaluate((el) => (el as HTMLAudioElement).currentTime)
  expect(afterSkip).toBeCloseTo(10.5, 0)

  await expectNoHorizontalScroll(page)
  expect(errors).toEqual([])
})

test('lesson page at 375px: cassette wraps without overflow', async ({ page }) => {
  await installStudentApi(page)
  await page.setViewportSize({ width: 375, height: 800 })
  await page.goto('/lessons/L1')
  await expect(page.locator('.cassette')).toBeVisible()
  await expect(page.getByRole('button', { name: 'تشغيل' })).toBeVisible()
  await expectNoHorizontalScroll(page)
})

test('dashboard: search filters with empty state, join dialog submits', async ({ page }) => {
  const capture: { joinBody?: unknown } = {}
  await installStudentApi(page, capture)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/dashboard')

  await expect(page.getByText('شرح كتاب الطهارة')).toBeVisible()
  const search = page.getByLabel('بحث', { exact: true })
  await search.fill('الفاتحة')
  await expect(page.getByText('شرح كتاب الطهارة')).toBeHidden()
  await expect(page.getByText('تفسير سورة الفاتحة')).toBeVisible()
  await search.fill('لا شيء هنا')
  await expect(page.getByText('لا نتائج مطابقة')).toBeVisible()
  await search.fill('')

  await page.getByRole('button', { name: 'انضم برمز السلسلة' }).click()
  const dialog = page.getByRole('dialog', { name: 'الانضمام إلى حلقة برمزها' })
  await expect(dialog).toBeVisible()
  await expect(dialog).toContainText('أدخل رمز الحلقة الذي شاركه معك شيخك')
  await dialog.getByLabel('الرمز').fill('MAJLIS-TEST')
  await dialog.getByRole('button', { name: 'إرسال طلب الانضمام' }).click()
  // Preview success panel stays in-dialog until تم closes it.
  await expect(dialog).toContainText('تم إرسال طلبك إلى الشيخ. ستصلك النتيجة بعد مراجعة الطلب.')
  expect(capture.joinBody).toMatchObject({ code: 'MAJLIS-TEST' })
  await dialog.getByRole('button', { name: 'تم', exact: true }).click()
  await expect(dialog).toBeHidden()
  await expectNoHorizontalScroll(page)
})

test('course page: tabs switch, lesson search filters, attempts link present', async ({ page }) => {
  await installStudentApi(page)
  await page.setViewportSize({ width: 1440, height: 900 })
  await page.goto('/courses/C1')

  await expect(page.getByText('الدرس الأول: باب المياه')).toBeVisible()
  const lessonSearch = page.getByLabel('بحث', { exact: true })
  await lessonSearch.fill('النجاسة')
  await expect(page.getByText('الدرس الأول: باب المياه')).toBeHidden()
  await expect(page.getByText('الدرس الثاني: أحكام النجاسة')).toBeVisible()
  await lessonSearch.fill('')

  await page.getByRole('tab', { name: /الاختبارات/ }).click()
  await expect(page.getByText('اختبار باب المياه')).toBeVisible()
  await expect(page.getByRole('link', { name: 'محاولاتي' })).toHaveAttribute('href', '/exams/E1/mine')
  await expect(page.getByRole('link', { name: 'دخول الاختبار' })).toHaveAttribute('href', '/exams/E1')
  await expectNoHorizontalScroll(page)
})

test('lesson, dashboard and course at 768px: visible without overflow', async ({ page }) => {
  await installStudentApi(page)
  await page.setViewportSize({ width: 768, height: 900 })

  await page.goto('/lessons/L1')
  await expect(page.locator('.cassette')).toBeVisible()
  await expect(page.getByRole('button', { name: 'تشغيل' })).toBeVisible()
  await expectNoHorizontalScroll(page)

  await page.goto('/dashboard')
  await expect(page.getByText('شرح كتاب الطهارة')).toBeVisible()
  await expectNoHorizontalScroll(page)

  await page.goto('/courses/C1')
  await expect(page.getByText('الدرس الأول: باب المياه')).toBeVisible()
  await page.getByRole('tab', { name: /الاختبارات/ }).click()
  await expect(page.getByText('اختبار باب المياه')).toBeVisible()
  await expectNoHorizontalScroll(page)
})

test('dashboard and course at 375px: row lists wrap without overflow', async ({ page }) => {
  await installStudentApi(page)
  await page.setViewportSize({ width: 375, height: 800 })
  await page.goto('/dashboard')
  await expect(page.getByText('شرح كتاب الطهارة')).toBeVisible()
  await expectNoHorizontalScroll(page)

  await page.goto('/courses/C1')
  await expect(page.getByText('الدرس الأول: باب المياه')).toBeVisible()
  await page.getByRole('tab', { name: /الاختبارات/ }).click()
  await expect(page.getByText('اختبار باب المياه')).toBeVisible()
  await expectNoHorizontalScroll(page)
})
