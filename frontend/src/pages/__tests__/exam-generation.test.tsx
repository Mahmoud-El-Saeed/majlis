import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { CourseExamsPage, ExamDetailManagePage } from '../ExamAuthor'
import { CoursePage } from '../Course'
import { ToastProvider } from '../../components/Toast'
import { detailById, str } from '../../i18n'

function renderWithProviders(ui: React.ReactNode, initialEntry = '/teach/courses/C1/exams') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <ToastProvider>
        <MemoryRouter initialEntries={[initialEntry]}>{ui}</MemoryRouter>
      </ToastProvider>
    </QueryClientProvider>,
  )
}

const DRAFT_EXAM = {
  id: 'E1',
  course_id: 'C1',
  lesson_id: 'L1',
  title: 'اختبار المسودة',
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
  questions: [
    {
      id: 'Q1',
      exam_id: 'E1',
      type: 'mcq',
      prompt: 'سؤال',
      options: ['أ', 'ب'],
      correct_index: 0,
      correct_answer: null,
      max_score: 2,
      position: 0,
      created_at: '2026-01-01T00:00:00Z',
    },
  ],
}

describe('AI exam generation (ticket 05)', () => {
  beforeEach(() => {
    vi.unstubAllGlobals()
  })

  it('submits the configured scope/types/counts/scores and opens the ready draft', async () => {
    const bodies: Array<Record<string, unknown>> = []
    let statusPolls = 0
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const u = String(url)
        const method = (init?.method ?? 'GET').toUpperCase()
        if (u.endsWith('/courses/C1/exams') && method === 'GET') {
          return new Response(JSON.stringify([]), { status: 200 })
        }
        if (u.endsWith('/courses/C1/lessons')) {
          return new Response(
            JSON.stringify([
              { id: 'L1', course_id: 'C1', title: 'درس أول', status: 'ready', attachment_count: 0, transcription_status: 'ready' },
              { id: 'L2', course_id: 'C1', title: 'درس ثاني', status: 'ready', attachment_count: 0, transcription_status: 'ready' },
            ]),
            { status: 200 },
          )
        }
        if (u.endsWith('/courses/C1/exams/generate') && method === 'POST') {
          bodies.push(JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>)
          return new Response(
            JSON.stringify({
              id: 'G1',
              course_id: 'C1',
              status: 'processing',
              error: null,
              exam_id: null,
              created_at: '2026-01-01T00:00:00Z',
            }),
            { status: 202 },
          )
        }
        if (u.endsWith('/courses/C1/exams/generations/G1')) {
          statusPolls += 1
          return new Response(
            JSON.stringify({
              id: 'G1',
              course_id: 'C1',
              status: 'ready',
              error: null,
              exam_id: 'E1',
              created_at: '2026-01-01T00:00:00Z',
              completed_at: '2026-01-01T00:00:05Z',
            }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({ detail: 'Not found.' }), { status: 404 })
      }),
    )
    renderWithProviders(
      <Routes>
        <Route path="/teach/courses/:id/exams" element={<CourseExamsPage />} />
        <Route path="/teach/exams/:examId" element={<div>DRAFT-PAGE</div>} />
      </Routes>,
    )
    await waitFor(() => expect(screen.getByRole('button', { name: str.examGenerate })).toBeInTheDocument())
    await userEvent.click(screen.getByRole('button', { name: str.examGenerate }))

    const titleInput = await screen.findByLabelText(str.examTitleOptional)
    await userEvent.type(titleInput, 'اختبار جديد')
    await userEvent.selectOptions(screen.getByLabelText(str.examScope), 'lesson')
    await userEvent.selectOptions(screen.getByLabelText(str.examSelectLesson), 'L1')
    const mcqCount = screen.getByLabelText(`${str.examTypeMcq} — ${str.examCountLabel}`)
    const mcqScore = screen.getByLabelText(`${str.examTypeMcq} — ${str.examScoreLabel}`)
    await userEvent.clear(mcqCount)
    await userEvent.type(mcqCount, '2')
    await userEvent.clear(mcqScore)
    await userEvent.type(mcqScore, '3')
    const tfCount = screen.getByLabelText(`${str.examTypeTf} — ${str.examCountLabel}`)
    await userEvent.clear(tfCount)
    await userEvent.type(tfCount, '0')
    const essayCount = screen.getByLabelText(`${str.examTypeEssay} — ${str.examCountLabel}`)
    await userEvent.clear(essayCount)
    await userEvent.type(essayCount, '1')
    const essayScore = screen.getByLabelText(`${str.examTypeEssay} — ${str.examScoreLabel}`)
    await userEvent.clear(essayScore)
    await userEvent.type(essayScore, '4')
    await userEvent.selectOptions(screen.getByLabelText(str.examDifficulty), 'hard')
    await userEvent.type(screen.getByLabelText(str.examExampleQuestions), 'مثال للسؤال')

    expect((screen.getByLabelText(str.examLanguage) as HTMLSelectElement).value).toBe('ar')
    fireEvent.click(screen.getByRole('button', { name: str.examGenerateSubmit }))

    await waitFor(() => expect(bodies).toHaveLength(1))
    expect(bodies[0]).toMatchObject({
      title: 'اختبار جديد',
      scope: 'lesson',
      lesson_ids: ['L1'],
      difficulty: 'hard',
      language: 'ar',
      example_questions: 'مثال للسؤال',
      specs: [
        { type: 'mcq', count: 2, score: 3 },
        { type: 'essay', count: 1, score: 4 },
      ],
    })
    await waitFor(() => expect(statusPolls).toBeGreaterThan(0), { timeout: 3000 })
    await waitFor(() => expect(screen.getByText('DRAFT-PAGE')).toBeInTheDocument(), {
      timeout: 3000,
    })
  })

  it('creates a manual exam as a draft and opens it for editing', async () => {
    const posts: Array<Record<string, unknown>> = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const u = String(url)
        const method = (init?.method ?? 'GET').toUpperCase()
        if (u.endsWith('/courses/C1/exams') && method === 'GET') {
          return new Response(JSON.stringify([]), { status: 200 })
        }
        if (u.endsWith('/courses/C1/exams') && method === 'POST') {
          posts.push(JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>)
          return new Response(JSON.stringify(DRAFT_EXAM), { status: 201 })
        }
        if (u.endsWith('/exams/E1') && method === 'GET') {
          return new Response(JSON.stringify({ ...DRAFT_EXAM, questions: [] }), {
            status: 200,
          })
        }
        return new Response(JSON.stringify({ detail: 'Not found.' }), { status: 404 })
      }),
    )
    renderWithProviders(
      <Routes>
        <Route path="/teach/courses/:id/exams" element={<CourseExamsPage />} />
        <Route path="/teach/exams/:examId" element={<ExamDetailManagePage />} />
      </Routes>,
    )
    await waitFor(() =>
      expect(screen.getByRole('button', { name: /اختبار جديد/ })).toBeInTheDocument(),
    )
    await userEvent.click(screen.getByRole('button', { name: /اختبار جديد/ }))
    expect(await screen.findByText(str.examManualDraftHint)).toBeInTheDocument()
    await userEvent.type(screen.getByLabelText('عنوان الاختبار'), 'اختبار يدوي')
    fireEvent.click(screen.getByRole('button', { name: 'إنشاء' }))
    await waitFor(() => expect(posts).toHaveLength(1))
    expect(posts[0]).toMatchObject({ title: 'اختبار يدوي' })
    expect(await screen.findByText(str.examDraft, { exact: true })).toBeInTheDocument()
  })

  it('shows the Arabic busy detail when the vault keys are exhausted', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const u = String(url)
        const method = (init?.method ?? 'GET').toUpperCase()
        if (u.endsWith('/courses/C1/exams') && method === 'GET') {
          return new Response(JSON.stringify([]), { status: 200 })
        }
        if (u.endsWith('/courses/C1/lessons')) {
          return new Response(JSON.stringify([]), { status: 200 })
        }
        if (u.endsWith('/courses/C1/exams/generate') && method === 'POST') {
          return new Response(
            JSON.stringify({
              id: 'G2',
              course_id: 'C1',
              status: 'processing',
              error: null,
              exam_id: null,
              created_at: '2026-01-01T00:00:00Z',
            }),
            { status: 202 },
          )
        }
        if (u.endsWith('/courses/C1/exams/generations/G2')) {
          return new Response(
            JSON.stringify({
              id: 'G2',
              course_id: 'C1',
              status: 'failed',
              error: 'generation_quota_exceeded',
              exam_id: null,
              created_at: '2026-01-01T00:00:00Z',
            }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({ detail: 'Not found.' }), { status: 404 })
      }),
    )
    renderWithProviders(
      <Routes>
        <Route path="/teach/courses/:id/exams" element={<CourseExamsPage />} />
      </Routes>,
    )
    await waitFor(() => expect(screen.getByRole('button', { name: str.examGenerate })).toBeInTheDocument())
    await userEvent.click(screen.getByRole('button', { name: str.examGenerate }))
    fireEvent.click(await screen.findByRole('button', { name: str.examGenerateSubmit }))
    const alert = await screen.findByRole('alert', undefined, { timeout: 3000 })
    expect(alert).toHaveTextContent(detailById('llm_all_keys_unavailable'))
    expect(alert.textContent).not.toMatch(/try again/i)
  })

  it('shows a draft badge and publishes explicitly after hold-to-confirm', async () => {
    const publishes: string[] = []
    let published = false
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string, init?: RequestInit) => {
        const u = String(url)
        const method = (init?.method ?? 'GET').toUpperCase()
        if (u.endsWith('/exams/E1') && method === 'GET') {
          return new Response(
            JSON.stringify({ ...DRAFT_EXAM, status: published ? 'published' : 'draft' }),
            { status: 200 },
          )
        }
        if (u.endsWith('/exams/E1/draft/publish') && method === 'POST') {
          publishes.push(u)
          published = true
          return new Response(
            JSON.stringify({ ...DRAFT_EXAM, status: 'published' }),
            { status: 200 },
          )
        }
        return new Response(JSON.stringify({ detail: 'Not found.' }), { status: 404 })
      }),
    )
    renderWithProviders(
      <Routes>
        <Route path="/teach/exams/:examId" element={<ExamDetailManagePage />} />
      </Routes>,
      '/teach/exams/E1',
    )
    expect(await screen.findByText(str.examDraft)).toBeInTheDocument()
    await userEvent.click(screen.getByRole('button', { name: str.examPublish }))
    const dialog = await screen.findByRole('dialog', { name: str.examPublishConfirmTitle })
    const holdBtn = within(dialog).getByRole('button', {
      name: str.holdConfirmLabel(str.examPublishConfirmLabel),
    })
    fireEvent.keyDown(holdBtn, { key: 'Enter' })
    await waitFor(() => expect(publishes).toHaveLength(1), { timeout: 4000 })
    expect(await screen.findByText(str.examPublished)).toBeInTheDocument()
    const regenerate = screen.getByRole('link', { name: str.examGenerateRegenerate })
    expect(regenerate).toHaveAttribute('href', '/teach/courses/C1/exams?generate=1')
  })

  it('renders the student exam card as an ordinary exam with no draft/AI label', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        const u = String(url)
        if (u.endsWith('/courses/C1/my-enrollment')) {
          return new Response(
            JSON.stringify({ status: 'approved', course_title: 'سلسلة' }),
            { status: 200 },
          )
        }
        if (/\/courses\/C1$/.test(u)) {
          return new Response(JSON.stringify({ id: 'C1', title: 'سلسلة' }), { status: 200 })
        }
        if (u.endsWith('/courses/C1/lessons')) {
          return new Response(JSON.stringify([]), { status: 200 })
        }
        if (u.endsWith('/courses/C1/student-exams')) {
          return new Response(
            JSON.stringify([
              {
                id: 'E9',
                course_id: 'C1',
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
            ]),
            { status: 200 },
          )
        }
        if (u.endsWith('/courses/C1/attachments')) {
          return new Response(JSON.stringify([]), { status: 200 })
        }
        return new Response(JSON.stringify({ detail: 'Not found.' }), { status: 404 })
      }),
    )
    renderWithProviders(
      <Routes>
        <Route path="/courses/:id" element={<CoursePage />} />
      </Routes>,
      '/courses/C1',
    )
    const examsTab = await screen.findByRole('tab', { name: new RegExp(str.exams) })
    await userEvent.click(examsTab)
    expect(await screen.findByText('اختبار عادي')).toBeInTheDocument()
    expect(screen.queryByText(str.examDraft)).toBeNull()
    expect(screen.queryByText(/AI/)).toBeNull()
  })
})
