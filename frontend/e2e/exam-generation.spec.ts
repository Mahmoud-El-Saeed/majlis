import { expect, test, type Page, type Route } from '@playwright/test'
import { CORS_HEADERS, json } from './support/http'

// Ticket 05: AI exam generation draft → teacher review/edit → explicit publish.
// No network: the fake API mirrors the real assessment authoring contract.

const COURSE_ID = 'C1'
const EXAM_ID = 'E1'
const LESSON_ID = 'L1'

type FakeQuestion = {
  id: string
  exam_id: string
  type: 'mcq' | 'tf' | 'essay'
  prompt: string
  options: string[] | null
  correct_index: number | null
  correct_answer: boolean | null
  max_score: number
  position: number
  created_at: string
}

type FakeState = {
  published: boolean
  examTitle: string
  questions: FakeQuestion[]
  generateBodies: Array<Record<string, unknown>>
  publishCalls: number
}

function newState(): FakeState {
  return {
    published: false,
    examTitle: 'اختبار جديد',
    questions: [
      {
        id: 'Q1',
        exam_id: EXAM_ID,
        type: 'mcq',
        prompt: 'السؤال الأول',
        options: ['أ', 'ب'],
        correct_index: 0,
        correct_answer: null,
        max_score: 2,
        position: 0,
        created_at: '2026-01-01T00:00:00Z',
      },
    ],
    generateBodies: [],
    publishCalls: 0,
  }
}

function examOut(state: FakeState) {
  return {
    id: EXAM_ID,
    course_id: COURSE_ID,
    lesson_id: LESSON_ID,
    title: state.examTitle,
    description: null,
    attempts_limit: 1,
    duration_minutes: null,
    open_at: null,
    close_at: null,
    pass_score: 50,
    show_result: 'immediate',
    status: state.published ? 'published' : 'draft',
    created_by: 'T1',
    created_at: '2026-01-01T00:00:00Z',
  }
}

async function installTeacherApi(page: Page, state: FakeState) {
  await page.route('**/api/v1/**', async (route: Route) => {
    const request = route.request()
    const method = request.method()
    const path = new URL(request.url()).pathname.replace(/^.*\/api\/v1/, '') || '/'
    if (method === 'OPTIONS') {
      await route.fulfill({ status: 204, headers: { ...CORS_HEADERS }, body: '' })
      return
    }
    if (path === '/auth/me') {
      await json(route, {
        id: 'T1',
        email: 'teacher@example.com',
        full_name: 'معلم',
        role: 'teacher',
        is_verified: true,
      })
      return
    }
    if (path === `/courses/${COURSE_ID}/lessons` && method === 'GET') {
      await json(route, [
        {
          id: LESSON_ID,
          course_id: COURSE_ID,
          title: 'درس التوحيد',
          status: 'ready',
          transcription_status: 'ready',
          attachment_count: 0,
        },
      ])
      return
    }
    if (path === `/courses/${COURSE_ID}/exams` && method === 'GET') {
      await json(route, state.questions.length ? [examOut(state)] : [])
      return
    }
    if (path === `/courses/${COURSE_ID}/exams/generate` && method === 'POST') {
      state.generateBodies.push(
        JSON.parse(request.postData() ?? '{}') as Record<string, unknown>,
      )
      await json(
        route,
        {
          id: 'G1',
          course_id: COURSE_ID,
          status: 'processing',
          error: null,
          exam_id: null,
          created_at: '2026-01-01T00:00:00Z',
        },
        202,
      )
      return
    }
    if (path === `/courses/${COURSE_ID}/exams/generations/G1` && method === 'GET') {
      await json(route, {
        id: 'G1',
        course_id: COURSE_ID,
        status: 'ready',
        error: null,
        exam_id: EXAM_ID,
        created_at: '2026-01-01T00:00:00Z',
        completed_at: '2026-01-01T00:00:03Z',
      })
      return
    }
    if (path === `/exams/${EXAM_ID}` && method === 'GET') {
      await json(route, { ...examOut(state), questions: state.questions })
      return
    }
    const questionPath = path.match(/^\/questions\/([^/]+)$/)
    if (questionPath && method === 'PUT') {
      const body = JSON.parse(request.postData() ?? '{}') as { prompt?: string }
      const question = state.questions.find((q) => q.id === questionPath[1])
      if (question && body.prompt) question.prompt = body.prompt
      await json(route, question ?? state.questions[0])
      return
    }
    if (path === `/exams/${EXAM_ID}/draft/publish` && method === 'POST') {
      state.published = true
      state.publishCalls += 1
      await json(route, examOut(state))
      return
    }
    await json(route, { detail: 'Not found.' }, 404)
  })
}

test('mocked: teacher generates, edits a draft question, and publishes explicitly', async ({
  page,
}) => {
  const state = newState()
  await page.addInitScript(() => localStorage.setItem('mj_access', 'e2e-token'))
  await installTeacherApi(page, state)

  await page.goto(`/teach/courses/${COURSE_ID}/exams`)
  await page.getByRole('button', { name: 'توليد اختبار' }).click()
  const dialog = page.getByRole('dialog', { name: 'توليد اختبار جديد' })
  await expect(dialog).toBeVisible()

  await dialog.getByLabel('عنوان الاختبار (اختياري)').fill('اختبار الدرس')
  await dialog.getByLabel('النطاق').selectOption('lesson')
  await dialog.getByLabel('اختر درسًا').selectOption(LESSON_ID)
  const mcqCount = dialog.getByLabel('اختيار من متعدد — العدد')
  await mcqCount.fill('2')
  await dialog.getByLabel('اختيار من متعدد — درجة السؤال').fill('3')
  await dialog.getByLabel('صح / خطأ — العدد').fill('0')
  await dialog.getByLabel('مقالية — العدد').fill('1')
  await dialog.getByLabel('مقالية — درجة السؤال').fill('4')
  await dialog.getByLabel('الصعوبة').selectOption('hard')
  await dialog.getByLabel('أسئلة مثال (اختياري)').fill('مثال للسؤال')
  await expect(dialog.getByLabel('اللغة')).toHaveValue('ar')
  await dialog.getByRole('button', { name: 'ابدأ التوليد' }).click()

  await expect(page).toHaveURL(new RegExp(`/teach/exams/${EXAM_ID}$`))
  expect(state.generateBodies).toHaveLength(1)
  expect(state.generateBodies[0]).toMatchObject({
    title: 'اختبار الدرس',
    scope: 'lesson',
    lesson_ids: [LESSON_ID],
    difficulty: 'hard',
    language: 'ar',
    example_questions: 'مثال للسؤال',
    specs: [
      { type: 'mcq', count: 2, score: 3 },
      { type: 'essay', count: 1, score: 4 },
    ],
  })
  await expect(page.getByText('مسودة', { exact: true })).toBeVisible()

  await page.getByRole('button', { name: 'تحرير' }).click()
  await page.getByLabel('نص السؤال').fill('السؤال المعدل')
  await page.getByRole('button', { name: 'حفظ' }).click()
  await expect(page.getByText('السؤال المعدل')).toBeVisible()

  await page.getByRole('button', { name: 'نشر الاختبار' }).click()
  const holdBtn = page.getByRole('button', { name: /اضغط مطولًا — نشر/ })
  await holdBtn.dispatchEvent('keydown', { key: 'Enter' })
  await expect.poll(() => state.publishCalls, { timeout: 4000 }).toBe(1)
  await expect(page.getByText('منشور', { exact: true })).toBeVisible()
})

test('mocked: a manual exam starts as a draft and opens for editing until published', async ({
  page,
}) => {
  let published = false
  let publishCalls = 0
  let created: Record<string, unknown> | null = null
  await page.addInitScript(() => localStorage.setItem('mj_access', 'e2e-token'))
  await page.route('**/api/v1/**', async (route: Route) => {
    const request = route.request()
    const method = request.method()
    const path = new URL(request.url()).pathname.replace(/^.*\/api\/v1/, '') || '/'
    if (method === 'OPTIONS') {
      await route.fulfill({ status: 204, headers: { ...CORS_HEADERS }, body: '' })
      return
    }
    if (path === '/auth/me') {
      await json(route, {
        id: 'T1',
        email: 'teacher@example.com',
        full_name: 'معلم',
        role: 'teacher',
        is_verified: true,
      })
      return
    }
    if (path === `/courses/${COURSE_ID}/exams` && method === 'GET') {
      await json(route, [])
      return
    }
    if (path === `/courses/${COURSE_ID}/exams` && method === 'POST') {
      created = JSON.parse(request.postData() ?? '{}') as Record<string, unknown>
      await json(
        route,
        {
          id: 'E2',
          course_id: COURSE_ID,
          lesson_id: null,
          title: created.title,
          description: null,
          attempts_limit: 1,
          duration_minutes: null,
          open_at: null,
          close_at: null,
          pass_score: 50,
          show_result: 'immediate',
          status: 'draft',
          created_by: 'T1',
          created_at: '2026-01-01T00:00:00Z',
        },
        201,
      )
      return
    }
    if (path === '/exams/E2' && method === 'GET') {
      await json(route, {
        id: 'E2',
        course_id: COURSE_ID,
        lesson_id: null,
        title: created?.title ?? 'اختبار يدوي',
        description: null,
        attempts_limit: 1,
        duration_minutes: null,
        open_at: null,
        close_at: null,
        pass_score: 50,
        show_result: 'immediate',
        status: published ? 'published' : 'draft',
        created_by: 'T1',
        created_at: '2026-01-01T00:00:00Z',
        questions: [],
      })
      return
    }
    if (path === '/exams/E2/draft/publish' && method === 'POST') {
      published = true
      publishCalls += 1
      await json(route, {
        id: 'E2',
        course_id: COURSE_ID,
        lesson_id: null,
        title: created?.title ?? 'اختبار يدوي',
        description: null,
        attempts_limit: 1,
        duration_minutes: null,
        open_at: null,
        close_at: null,
        pass_score: 50,
        show_result: 'immediate',
        status: 'published',
        created_by: 'T1',
        created_at: '2026-01-01T00:00:00Z',
      })
      return
    }
    await json(route, { detail: 'Not found.' }, 404)
  })

  await page.goto(`/teach/courses/${COURSE_ID}/exams`)
  await page.getByRole('button', { name: 'اختبار جديد' }).click()
  const dialog = page.getByRole('dialog', { name: 'اختبار جديد' })
  await dialog.getByLabel('عنوان الاختبار').fill('اختبار يدوي')
  await dialog.getByRole('button', { name: 'إنشاء' }).click()
  await expect(page).toHaveURL(/\/teach\/exams\/E2$/)
  await expect(page.getByText('مسودة', { exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'نشر الاختبار' }).click()
  const holdBtn = page.getByRole('button', { name: /اضغط مطولًا — نشر/ })
  await holdBtn.dispatchEvent('keydown', { key: 'Enter' })
  await expect.poll(() => publishCalls, { timeout: 4000 }).toBe(1)
  await expect(page.getByText('منشور', { exact: true })).toBeVisible()
})

test('mocked: mobile 390px student sees an ordinary exam with no draft/AI label', async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 })
  await page.addInitScript(() => localStorage.setItem('mj_access', 'e2e-token'))
  await page.route('**/api/v1/**', async (route: Route) => {
    const request = route.request()
    const method = request.method()
    const path = new URL(request.url()).pathname.replace(/^.*\/api\/v1/, '') || '/'
    if (method === 'OPTIONS') {
      await route.fulfill({ status: 204, headers: { ...CORS_HEADERS }, body: '' })
      return
    }
    if (path === '/auth/me') {
      await json(route, {
        id: 'S1',
        email: 'student@example.com',
        full_name: 'طالب',
        role: 'student',
        is_verified: true,
      })
      return
    }
    if (path === `/courses/${COURSE_ID}/my-enrollment`) {
      await json(route, { status: 'approved', course_title: 'سلسلة' })
      return
    }
    if (path === `/courses/${COURSE_ID}`) {
      await json(route, { id: COURSE_ID, title: 'سلسلة' })
      return
    }
    if (path === `/courses/${COURSE_ID}/lessons`) {
      await json(route, [])
      return
    }
    if (path === `/courses/${COURSE_ID}/student-exams`) {
      await json(route, [
        {
          id: EXAM_ID,
          course_id: COURSE_ID,
          lesson_id: null,
          title: 'اختبار عادي',
          description: null,
          attempts_limit: 1,
          duration_minutes: null,
          open_at: null,
          close_at: null,
          pass_score: 50,
          show_result: 'immediate',
          attempts_used: 0,
          attempts_left: 1,
          window_status: 'open',
          has_in_progress: false,
          last_score: null,
        },
      ])
      return
    }
    if (path === `/courses/${COURSE_ID}/attachments`) {
      await json(route, [])
      return
    }
    await json(route, { detail: 'Not found.' }, 404)
  })

  await page.goto(`/courses/${COURSE_ID}`)
  await page.getByRole('tab', { name: /الاختبارات/ }).click()
  await expect(page.getByText('اختبار عادي')).toBeVisible()
  await expect(page.getByText('مسودة')).toHaveCount(0)
  await expect(page.getByText(/AI/)).toHaveCount(0)
})
