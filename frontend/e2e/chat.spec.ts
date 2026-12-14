import { expect, test, type Page, type Route } from '@playwright/test'
import { CORS_HEADERS, json } from './support/http'

// Ticket 04: per-course chat at the browser seam. The fake API returns
// the exact payloads the backend sends; no server or provider needed.

const LESSON = {
  id: 'L1',
  course_id: 'C1',
  title: 'درس التوحيد',
  description: null,
  lesson_date: null,
  pages_from: 90,
  pages_to: 100,
  media_type: 'audio',
  status: 'ready',
  transcription_status: 'ready',
  transcription_error: null,
  captions_version: 1,
  attachment_count: 0,
  audio_key: 'courses/C1/lessons/L1/audio.mp3',
  transcript_voice: 'أول ثاني',
  transcript_raw: 'أول ثاني',
  transcript_book: '',
  can_manage: false,
  created_at: '2026-01-01T00:00:00Z',
}

const VTT =
  'WEBVTT\n\n00:00:00.000 --> 00:00:01.500\nأول\n\n00:00:02.000 --> 00:00:03.500\nثاني\n'

function silentWav(seconds = 5): Buffer {
  const rate = 8000
  const samples = rate * seconds
  const buf = Buffer.alloc(44 + samples * 2)
  buf.write('RIFF', 0)
  buf.writeUInt32LE(36 + samples * 2, 4)
  buf.write('WAVE', 8)
  buf.write('fmt ', 12)
  buf.writeUInt32LE(16, 16)
  buf.writeUInt16LE(1, 20)
  buf.writeUInt16LE(1, 22)
  buf.writeUInt32LE(rate, 24)
  buf.writeUInt32LE(rate * 2, 28)
  buf.writeUInt16LE(2, 32)
  buf.writeUInt16LE(16, 34)
  buf.write('data', 36)
  buf.writeUInt32LE(samples * 2, 40)
  return buf
}

type ChatOpts = {
  chatEnabled?: boolean
  sessions?: Array<{ id: string; title: string }>
}

const STORED_SESSION = {
  id: 'S1',
  title: 'عنوان المحادثة',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  messages: [
    { position: 0, role: 'user', text: 'سؤال محفوظ أول', refused: false, citations: [] },
    {
      position: 1,
      role: 'assistant',
      text: 'إجابة محفوظة',
      refused: false,
      citations: [],
    },
  ],
}

async function installApi(page: Page, opts: ChatOpts = {}) {
  await page.route('https://media.test/**', (route) =>
    route.fulfill({ status: 200, contentType: 'audio/wav', body: silentWav() }),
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
    if (path === '/courses/C1/my-enrollment') {
      return json(route, {
        id: 'E1',
        course_id: 'C1',
        user_id: 'S1',
        status: 'approved',
        display_name: 'طالب',
        course_title: 'سلسلة التوحيد',
      })
    }
    if (path === '/courses/C1/knowledge/chat-status') {
      return json(route, {
        chat_enabled: opts.chatEnabled ?? true,
        quota_applies: true,
        daily_limit: 30,
        used_today: 29,
        remaining_today: 1,
      })
    }
    if (path === '/courses/C1/knowledge/chat-sessions' && method === 'GET') {
      return json(
        route,
        (opts.sessions ?? []).map((s) => ({
          id: s.id,
          title: s.title,
          created_at: '2026-01-01T00:00:00Z',
          updated_at: '2026-01-01T00:00:00Z',
        })),
      )
    }
    if (path === '/courses/C1/knowledge/chat-sessions/S1' && method === 'GET') {
      return json(route, STORED_SESSION)
    }
    if (path === '/courses/C1/knowledge/ask' && method === 'POST') {
      return json(route, {
        refused: false,
        session_id: 'S1',
        answer: 'التوحيد هو إفراد الله بالعبادة.',
        citations: [
          {
            lesson_id: 'L1',
            lesson_title: 'درس التوحيد',
            page_from: 90,
            page_to: 91,
            source_type: 'book',
            chunk_index: 3,
            start_ms: 2000,
            link: '/lessons/L1?t=2',
          },
        ],
      })
    }
    if (path === '/courses/C1') {
      return json(route, { id: 'C1', title: 'سلسلة التوحيد', book_title: 'كتاب التوحيد' })
    }
    if (path === '/courses/C1/lessons') return json(route, [])
    if (path === '/courses/C1/lessons/L1/attachments') return json(route, [])
    if (path === '/lessons/L1') return json(route, LESSON)
    if (path === '/lessons/L1/play') {
      return json(route, { playback_url: 'https://media.test/audio.wav', expires_in: 3600 })
    }
    if (path === '/lessons/L1/captions.vtt') {
      return route.fulfill({
        status: 200,
        contentType: 'text/vtt',
        headers: { ...CORS_HEADERS },
        body: VTT,
      })
    }
    return json(route, { detail: 'Not found.' }, 404)
  })
}

async function ask(page: Page) {
  await page.getByPlaceholder('اكتب سؤالك من محتوى الدروس…').fill('ما التوحيد؟')
  await page.getByRole('button', { name: 'اسأل' }).click()
  await expect(page.getByText('التوحيد هو إفراد الله بالعبادة.')).toBeVisible()
}

test('chat: grounded answer cites the lesson and jumps to the moment', async ({ page }) => {
  await installApi(page)
  await page.goto('/courses/C1/chat')
  await expect(page.getByText('المتبقي اليوم: 1')).toBeVisible()

  await ask(page)

  const citation = page.getByRole('link', { name: /درس التوحيد/ })
  await expect(citation).toBeVisible()
  await expect(citation).toHaveAttribute('href', '/lessons/L1?t=2')

  await citation.click()
  await expect(page).toHaveURL(/\/lessons\/L1\?t=2/)
  await expect(page.getByText('00:02')).toBeVisible()
})

test('chat: answering works at 390px', async ({ page }) => {
  await installApi(page)
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/courses/C1/chat')

  await ask(page)

  const citation = page.getByRole('link', { name: /درس التوحيد/ })
  await expect(citation).toBeVisible()
  await citation.click()
  await expect(page).toHaveURL(/\/lessons\/L1\?t=2/)
  await expect(page.getByText('00:02')).toBeVisible()
})

test('chat: stored thread restores from ?session= at 390px', async ({ page }) => {
  await installApi(page, { sessions: [{ id: 'S1', title: 'عنوان المحادثة' }] })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/courses/C1/chat?session=S1')

  await expect(page.getByText('سؤال محفوظ أول')).toBeVisible()
  await expect(page.getByText('إجابة محفوظة')).toBeVisible()
})

test('chat: sessions drawer opens at 390px and selecting loads the thread', async ({
  page,
}) => {
  await installApi(page, { sessions: [{ id: 'S1', title: 'عنوان المحادثة' }] })
  await page.setViewportSize({ width: 390, height: 844 })
  await page.goto('/courses/C1/chat')

  await page.getByRole('button', { name: 'محادثاتي' }).click()
  await page.getByRole('button', { name: 'عنوان المحادثة', exact: true }).click()

  await expect(page.getByText('إجابة محفوظة')).toBeVisible()
})

test('chat: gate closed shows unavailable copy and a disabled composer', async ({ page }) => {
  await installApi(page, { chatEnabled: false })
  await page.goto('/courses/C1/chat')

  await expect(page.getByText(/المحادثة الذكية غير متاحة بعد/)).toBeVisible()
  await expect(page.getByPlaceholder('اكتب سؤالك من محتوى الدروس…')).toBeDisabled()
})
