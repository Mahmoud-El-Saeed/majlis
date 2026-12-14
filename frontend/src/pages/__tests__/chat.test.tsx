import { beforeEach, describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { ChatPage } from '../Chat'
import { AdminPage } from '../Admin'
import { ToastProvider } from '../../components/Toast'
import { localizeDetail, str } from '../../i18n'

// Ticket 04: chat surface over fetch stubs (course-tabs pattern). The
// stub records every URL so gating tests can prove gated students fire
// no chat-status/ask at all.

type StubConfig = {
  enrollmentStatus?: string
  chatEnabled?: boolean
  remainingToday?: number | null
  askStatus?: number
  askBody?: unknown
  sessions?: Array<{ id: string; title: string }>
  sessionDetail?: {
    id: string
    title: string
    messages: Array<{
      position: number
      role: string
      text: string
      refused: boolean
      citations: unknown[]
    }>
  }
}

const STORED_DETAIL = {
  id: 'S1',
  title: 'عنوان المحادثة',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-01T00:00:00Z',
  messages: [
    {
      position: 0,
      role: 'user',
      text: 'سؤال محفوظ أول',
      refused: false,
      citations: [],
    },
    {
      position: 1,
      role: 'assistant',
      text: 'إجابة محفوظة',
      refused: false,
      citations: [
        {
          lesson_id: 'L1',
          lesson_title: 'درس التوحيد',
          page_from: 90,
          page_to: 91,
          source_type: 'book',
          chunk_index: 3,
          start_ms: 90000,
          link: '/lessons/L1?t=90',
        },
      ],
    },
  ],
}

const ASK_GROUNDED = {
  refused: false,
  answer: 'التوحيد هو إفراد الله بالعبادة.',
  citations: [
    {
      lesson_id: 'L1',
      lesson_title: 'درس التوحيد',
      page_from: 90,
      page_to: 91,
      source_type: 'book',
      chunk_index: 3,
      start_ms: 90000,
      link: '/lessons/L1?t=90',
    },
  ],
}

function stubApi(config: StubConfig = {}) {
  const calls: string[] = []
  const askBodies: Array<Record<string, unknown>> = []
  const deletes: string[] = []
  let askCalls = 0
  const chatEnabled = config.chatEnabled ?? true
  const remaining = config.remainingToday === undefined ? 29 : config.remainingToday
  let sessions = config.sessions ?? []
  const detail = config.sessionDetail ?? STORED_DETAIL
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const u = String(url).split('?')[0]
      calls.push(u)
      const method = init?.method ?? 'GET'
      if (u.includes('/knowledge/ask')) {
        askCalls += 1
        askBodies.push(JSON.parse(String(init?.body ?? '{}')) as Record<string, unknown>)
        const status = config.askStatus ?? 200
        const body =
          config.askBody ??
          (status === 200
            ? ASK_GROUNDED
            : { detail: 'All AI provider keys are exhausted or disabled.' })
        return new Response(JSON.stringify(body), { status })
      }
      const sessionMatch = u.match(/\/knowledge\/chat-sessions\/([^/?]+)$/)
      if (sessionMatch && method === 'DELETE') {
        deletes.push(sessionMatch[1])
        sessions = sessions.filter((s) => s.id !== sessionMatch[1])
        return new Response(null, { status: 204 })
      }
      if (sessionMatch) {
        if (sessionMatch[1] === 'REVOKED') {
          return new Response(JSON.stringify({ detail: 'Not authorized.' }), {
            status: 403,
          })
        }
        return sessionMatch[1] === detail.id
          ? new Response(JSON.stringify(detail), { status: 200 })
          : new Response(JSON.stringify({ detail: 'Chat session not found.' }), {
              status: 404,
            })
      }
      if (u.endsWith('/knowledge/chat-sessions')) {
        return new Response(
          JSON.stringify(
            sessions.map((s) => ({
              id: s.id,
              title: s.title,
              created_at: '2026-01-01T00:00:00Z',
              updated_at: '2026-01-01T00:00:00Z',
            })),
          ),
          { status: 200 },
        )
      }
      if (u.endsWith('/knowledge/chat-status')) {
        return new Response(
          JSON.stringify({
            chat_enabled: chatEnabled,
            quota_applies: true,
            daily_limit: 30,
            used_today: remaining == null ? 0 : 30 - remaining,
            remaining_today: remaining,
          }),
          { status: 200 },
        )
      }
      if (u.endsWith('/knowledge/eval/latest')) {
        return new Response(
          JSON.stringify({
            gate_status: 'passed',
            effective_status: 'stale',
            stored_pipeline_version: 'legacy-one-shot',
            serving_pipeline_version: 'oneshot-r1-p1',
            run: null,
          }),
          { status: 200 },
        )
      }
      if (u.endsWith('/my-enrollment')) {
        const status = config.enrollmentStatus ?? 'approved'
        // 'none' (never joined) and 'writer' (owner/admin preview) both
        // have no enrollment row — the course read tells them apart.
        return new Response(
          JSON.stringify(
            status === 'none' || status === 'writer'
              ? null
              : { status, course_title: 'سلسلة التوحيد' },
          ),
          { status: 200 },
        )
      }
      if (/\/courses\/C1$/.test(u)) {
        return config.enrollmentStatus === 'writer'
          ? new Response(
              JSON.stringify({
                id: 'C1',
                title: 'سلسلة التوحيد',
                book_title: 'كتاب التوحيد',
                created_by: 'T1',
              }),
              { status: 200 },
            )
          : new Response(JSON.stringify({ detail: 'Not authorized.' }), { status: 403 })
      }
      if (u.endsWith('/courses')) {
        return new Response(JSON.stringify([{ id: 'C1', title: 'سلسلة التوحيد' }]), {
          status: 200,
        })
      }
      if (u.endsWith('/invites')) {
        return new Response(JSON.stringify({ invites: [] }), { status: 200 })
      }
      return new Response(JSON.stringify({ detail: 'Not found' }), { status: 404 })
    }),
  )
  return {
    calls,
    askBodies,
    deletes,
    get askCalls() {
      return askCalls
    },
  }
}

function renderChat(initialEntry = '/courses/C1/chat') {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  return render(
    <QueryClientProvider client={qc}>
      <MemoryRouter initialEntries={[initialEntry]}>
        <Routes>
          <Route path="/courses/:id/chat" element={<ChatPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  )
}

async function askQuestion(question: string) {
  const input = screen.getByPlaceholderText(str.chatPlaceholder)
  fireEvent.change(input, { target: { value: question } })
  fireEvent.click(screen.getByRole('button', { name: str.chatAsk }))
}

describe('per-course chat (ticket 04)', () => {
  beforeEach(() => {
    vi.unstubAllGlobals()
  })

  it('grounded answer renders with a citation link to the exact moment', async () => {
    stubApi()
    renderChat()
    expect(await screen.findByText(str.chatRemainingToday(29))).toBeInTheDocument()

    await askQuestion('ما التوحيد؟')

    expect(await screen.findByText('التوحيد هو إفراد الله بالعبادة.')).toBeInTheDocument()
    const link = screen.getByRole('link', { name: /درس التوحيد/ })
    expect(link).toHaveAttribute('href', '/lessons/L1?t=90')
    expect(link.textContent).toContain('صفحات 90 – 91')
    expect(link.textContent).toContain('01:30')
  })

  it('refusal shows the Arabic not-explained copy, not an invented answer', async () => {
    stubApi({ askBody: { refused: true, answer: null, citations: [] } })
    renderChat()
    await screen.findByText(str.chatRemainingToday(29))

    await askQuestion('ما حكم الصيام في الطب؟')

    expect(await screen.findByText(str.chatRefused)).toBeInTheDocument()
  })

  it('busy 503 localizes to Arabic without telling the user to retry', async () => {
    stubApi({ askStatus: 503 })
    renderChat()
    await screen.findByText(str.chatRemainingToday(29))

    await askQuestion('ما التوحيد؟')

    const alert = await screen.findByText(/غير متاحة حاليًا/)
    expect(alert.textContent).not.toMatch(/أعد المحاولة/)
  })

  it('gate closed disables the composer and fires no ask', async () => {
    const stub = stubApi({ chatEnabled: false })
    renderChat()

    expect(
      await screen.findByText(localizeDetail('AI chat is not available yet.')),
    ).toBeInTheDocument()
    expect(screen.getByPlaceholderText(str.chatPlaceholder)).toBeDisabled()
    expect(screen.getByRole('button', { name: str.chatAsk })).toBeDisabled()
    await waitFor(() => expect(stub.askCalls).toBe(0))
  })

  it('exhausted quota disables the composer with the quota copy', async () => {
    stubApi({ remainingToday: 0 })
    renderChat()

    expect(
      await screen.findByText(localizeDetail('Daily chat quota exceeded.')),
    ).toBeInTheDocument()
    expect(screen.getByPlaceholderText(str.chatPlaceholder)).toBeDisabled()
  })

  it('pending student sees the status card and fires no chat calls', async () => {
    const stub = stubApi({ enrollmentStatus: 'pending' })
    renderChat()

    expect(await screen.findByTestId('enrollment-status-card')).toBeInTheDocument()
    await waitFor(() => {
      expect(stub.calls.some((u) => u.includes('/knowledge/'))).toBe(false)
    })
    expect(screen.queryByPlaceholderText(str.chatPlaceholder)).toBeNull()
  })

  it('writer preview (no enrollment row) reaches the composer and can ask', async () => {
    stubApi({ enrollmentStatus: 'writer' })
    renderChat()
    expect(await screen.findByText(str.chatRemainingToday(29))).toBeInTheDocument()

    await askQuestion('ما التوحيد؟')

    expect(await screen.findByText('التوحيد هو إفراد الله بالعبادة.')).toBeInTheDocument()
  })

  it('never-joined visitor sees the join prompt, no chat calls', async () => {
    const stub = stubApi({ enrollmentStatus: 'none' })
    renderChat()

    expect(await screen.findByText(/لم تنضم بعد/)).toBeInTheDocument()
    await waitFor(() => {
      expect(stub.calls.some((u) => u.includes('/knowledge/'))).toBe(false)
    })
  })

  it('selecting a session loads its stored thread and follow-ups send its id', async () => {
    const stub = stubApi({ sessions: [{ id: 'S1', title: 'عنوان المحادثة' }] })
    renderChat()
    await screen.findByText(str.chatRemainingToday(29))

    fireEvent.click(screen.getByRole('button', { name: 'عنوان المحادثة' }))
    expect(await screen.findByText('سؤال محفوظ أول')).toBeInTheDocument()
    expect(await screen.findByText('إجابة محفوظة')).toBeInTheDocument()

    await askQuestion('وما أنواعه؟')
    expect(await screen.findByText('التوحيد هو إفراد الله بالعبادة.')).toBeInTheDocument()
    expect(stub.askBodies.at(-1)).toMatchObject({ question: 'وما أنواعه؟', session_id: 'S1' })
  })

  it('refresh with ?session= restores the stored thread', async () => {
    stubApi({ sessions: [{ id: 'S1', title: 'عنوان المحادثة' }] })
    renderChat('/courses/C1/chat?session=S1')

    expect(await screen.findByText('سؤال محفوظ أول')).toBeInTheDocument()
    expect(await screen.findByText('إجابة محفوظة')).toBeInTheDocument()
  })

  it('new conversation clears the thread and the next ask sends no session id', async () => {
    const stub = stubApi({ sessions: [{ id: 'S1', title: 'عنوان المحادثة' }] })
    renderChat('/courses/C1/chat?session=S1')
    expect(await screen.findByText('إجابة محفوظة')).toBeInTheDocument()

    fireEvent.click(screen.getByRole('button', { name: str.chatNew }))
    await waitFor(() => expect(screen.queryByText('إجابة محفوظة')).toBeNull())

    await askQuestion('سؤال جديد كليًا؟')
    expect(await screen.findByText('التوحيد هو إفراد الله بالعبادة.')).toBeInTheDocument()
    expect(stub.askBodies.at(-1)).not.toHaveProperty('session_id')
  })

  it('deleting a session hold-confirms, removes it, and clears the open thread', async () => {
    const stub = stubApi({ sessions: [{ id: 'S1', title: 'عنوان المحادثة' }] })
    renderChat('/courses/C1/chat?session=S1')
    expect(await screen.findByText('إجابة محفوظة')).toBeInTheDocument()

    fireEvent.click(
      screen.getByRole('button', { name: str.chatDeleteSessionLabel('عنوان المحادثة') }),
    )
    const dialog = await screen.findByRole('dialog', { name: str.chatDeleteTitle })
    const holdBtn = within(dialog).getByRole('button', {
      name: `اضغط مطولًا — ${str.chatDeleteConfirm}`,
    })
    fireEvent.keyDown(holdBtn, { key: 'Enter' })
    await waitFor(() => expect(stub.deletes).toEqual(['S1']), { timeout: 4000 })

    await waitFor(() =>
      expect(screen.queryByRole('button', { name: 'عنوان المحادثة' })).toBeNull(),
    )
    await waitFor(() => expect(screen.queryByText('إجابة محفوظة')).toBeNull())
  })

  it('foreign session id in the URL shows the localized not-found copy', async () => {
    stubApi()
    renderChat('/courses/C1/chat?session=ZZZ')

    expect(await screen.findByText('المحادثة غير موجودة')).toBeInTheDocument()
  })

  it('revoked access to a URL session shows the localized 403 copy, not "not found"', async () => {
    stubApi()
    renderChat('/courses/C1/chat?session=REVOKED')

    expect(await screen.findByText('لا تملك صلاحية للقيام بذلك')).toBeInTheDocument()
    expect(screen.queryByText('المحادثة غير موجودة')).toBeNull()
  })

  it('admin panel claims stale for a version-mismatched pass', async () => {
    stubApi()
    const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    render(
      <QueryClientProvider client={qc}>
        <ToastProvider>
          <MemoryRouter initialEntries={['/admin']}>
            <Routes>
              <Route path="/admin" element={<AdminPage />} />
            </Routes>
          </MemoryRouter>
        </ToastProvider>
      </QueryClientProvider>,
    )

    // Another Admin panel has its own course select with the same
    // label; scope to the quality-gate panel by its heading.
    const panel = (await screen.findByText(str.ragGateTitle)).closest('div')!
    const select = within(panel).getByLabelText(str.ragCourse)
    await within(panel).findByRole('option', { name: 'سلسلة التوحيد' })
    await userEvent.selectOptions(select, 'C1')

    expect(await screen.findByText(str.ragGateStale)).toBeInTheDocument()
    // The lying "passed — chat open" label must not render when stale.
    expect(screen.queryByText(str.ragGatePassed)).toBeNull()
  })
})
