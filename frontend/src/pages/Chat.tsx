import { useEffect, useRef, useState, type FormEvent } from 'react'
import { Link, useParams, useSearchParams } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../api/client'
import { api } from '../api/http'
import type {
  ChatMessageOut,
  ChatSessionDetailOut,
  ChatSessionOut,
  CitationOut,
  CourseOut,
  EnrollmentOut,
  KnowledgeAnswerOut,
  KnowledgeChatStatusOut,
} from '../api/types'
import { canViewContent } from '../features/enrollment/gates'
import { citationHref, formatTimestampMs } from '../features/chat/helpers'
import { localizeDetail, str } from '../i18n'
import { ConfirmDialog } from '../components/ConfirmDialog'
import { EnrollmentStatusCard, type GatedStatus } from '../components/EnrollmentStatusCard'
import { Skeleton } from '../components/Skeleton'
import { StarDivider } from '../components/Star8'

type ChatMessage = {
  id: number
  role: 'user' | 'assistant' | 'refused' | 'error'
  text: string
  citations?: CitationOut[]
}

/** Ticket 04: per-course chat over the Knowledge core. Enrollment
 *  gating mirrors CoursePage exactly — gated students see the status
 *  card and never fire chat-status/ask; the backend stays authoritative
 *  (403/409/429/503 all localize through the detail catalog). */
export function ChatPage() {
  const { id = '' } = useParams()
  const myEnrollment = useQuery({
    queryKey: ['my-enrollment', id],
    queryFn: () => api.get<EnrollmentOut | null>(`/courses/${id}/my-enrollment`),
    retry: false,
  })

  const status = myEnrollment.data === null ? null : (myEnrollment.data?.status ?? null)
  const gatedStatus: GatedStatus | null =
    status === 'pending' || status === 'rejected' || status === 'blocked' ? status : null
  // Writer preview (ticket 04 review): my-enrollment is null both for
  // never-joined students AND for owner/admins (no enrollment row), so
  // null alone cannot decide. The course read is backend-gated by
  // can_view — a 200 here means owner/admin (approved students have a
  // row and never reach this query); a 403 means genuinely not joined.
  const writerCourse = useQuery({
    queryKey: ['course', id],
    queryFn: () => api.get<CourseOut>(`/courses/${id}`),
    enabled: myEnrollment.isSuccess && myEnrollment.data === null,
    retry: false,
  })
  const isWriterPreview = myEnrollment.data === null && writerCourse.isSuccess
  const canView =
    (myEnrollment.data !== null && canViewContent(status ?? undefined)) ||
    isWriterPreview
  const title = writerCourse.data?.title ?? myEnrollment.data?.course_title ?? null

  return (
    <main className="mx-auto w-full max-w-3xl px-4 pt-10 sm:px-6">
      {title && (
        <h1 dir="auto" className="font-heading text-3xl font-bold">
          {title}
        </h1>
      )}
      <StarDivider />
      {(myEnrollment.isPending ||
        (myEnrollment.data === null && writerCourse.isPending)) && (
        <Skeleton label={str.chatTitle} className="h-40 rounded-2xl" />
      )}
      {myEnrollment.isError && (
        <div className="card mt-4 rounded-2xl p-4 text-center" role="alert">
          <p>{str.enrollmentCheckFailed}</p>
          <button
            type="button"
            onClick={() => myEnrollment.refetch()}
            className="btn-secondary transition-ui mt-3 rounded-xl px-4 py-1.5 text-sm"
          >
            {str.retry}
          </button>
        </div>
      )}
      {myEnrollment.data === null && writerCourse.isError && (
        <div className="card mt-4 rounded-2xl p-4 text-center">
          <p>{str.chatJoinPrompt}</p>
          <Link to="/dashboard" className="btn-primary transition-ui mt-3 inline-block rounded-xl px-4 py-1.5">
            {str.chatJoinCta}
          </Link>
        </div>
      )}
      {gatedStatus && (
        <div className="mt-4">
          <EnrollmentStatusCard status={gatedStatus} />
        </div>
      )}
      {canView && <ChatComposer courseId={id} />}
    </main>
  )
}

/** Ticket 04 Slice 4C: stored messages → local bubbles. A refused stored
 *  assistant turn renders with the same frontend-owned refusal copy as a
 *  live refusal (its stored text is empty by design). */
function storedToLocal(
  stored: ChatMessageOut[],
  nextId: () => number,
): ChatMessage[] {
  return stored.map((m) =>
    m.role === 'user'
      ? { id: nextId(), role: 'user' as const, text: m.text }
      : m.refused
        ? { id: nextId(), role: 'refused' as const, text: str.chatRefused }
        : {
            id: nextId(),
            role: 'assistant' as const,
            text: m.text,
            citations: m.citations ?? [],
          },
  )
}

function ChatComposer({ courseId }: { courseId: string }) {
  const qc = useQueryClient()
  const [messages, setMessages] = useState<ChatMessage[]>([])
  const [input, setInput] = useState('')
  const idRef = useRef(0)
  const nextId = () => ++idRef.current

  // Slice 4C: the server is the history store; ?session= is a private,
  // account-scoped selection (deep-link/refresh-safe, never a share link).
  const [searchParams, setSearchParams] = useSearchParams()
  const selectedId = searchParams.get('session')
  const [sessionsOpen, setSessionsOpen] = useState(false)
  const [deleteTarget, setDeleteTarget] = useState<ChatSessionOut | null>(null)
  const loadedForRef = useRef<string | null>(null)

  const selectSession = (id: string | null) => {
    setSearchParams(id ? { session: id } : {})
    setSessionsOpen(false)
  }

  const sessionsQ = useQuery({
    queryKey: ['chat-sessions', courseId],
    queryFn: () =>
      api.get<ChatSessionOut[]>(`/courses/${courseId}/knowledge/chat-sessions?limit=200`),
    retry: false,
  })
  const detailQ = useQuery({
    queryKey: ['chat-session', courseId, selectedId],
    queryFn: () =>
      api.get<ChatSessionDetailOut>(
        `/courses/${courseId}/knowledge/chat-sessions/${selectedId}`,
      ),
    enabled: !!selectedId,
    retry: false,
  })

  useEffect(() => {
    if (!selectedId) {
      loadedForRef.current = null
      setMessages([])
      return
    }
    const detail = detailQ.data
    if (detail && detail.id === selectedId && loadedForRef.current !== selectedId) {
      loadedForRef.current = selectedId
      setMessages(storedToLocal(detail.messages, nextId))
    }
    // nextId is a stable ref-based counter; detailQ.data identity is the trigger.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selectedId, detailQ.data])

  const statusQ = useQuery({
    queryKey: ['chat-status', courseId],
    queryFn: () =>
      api.get<KnowledgeChatStatusOut>(`/courses/${courseId}/knowledge/chat-status`),
    retry: false,
  })
  const status = statusQ.data
  const quotaExhausted =
    status?.quota_applies === true && status.remaining_today === 0

  const ask = useMutation({
    mutationFn: (question: string) =>
      api.post<KnowledgeAnswerOut>(`/courses/${courseId}/knowledge/ask`, {
        question,
        ...(selectedId ? { session_id: selectedId } : {}),
      }),
    onSuccess: (data) => {
      const id = ++idRef.current
      if (data.refused) {
        setMessages((m) => [...m, { id, role: 'refused', text: str.chatRefused }])
      } else {
        setMessages((m) => [
          ...m,
          {
            id,
            role: 'assistant',
            text: data.answer ?? '',
            citations: data.citations ?? [],
          },
        ])
      }
      // Create-on-first-ask: adopt the server-minted conversation so the
      // next question continues it; the sessions list re-reads order/title.
      // The local bubbles already hold the just-persisted turn, so mark
      // the session loaded — the detail fetch must not replace them.
      if (data.session_id && data.session_id !== selectedId) {
        loadedForRef.current = data.session_id
        setSearchParams({ session: data.session_id })
      }
      void qc.invalidateQueries({ queryKey: ['chat-status', courseId] })
      void qc.invalidateQueries({ queryKey: ['chat-sessions', courseId] })
    },
    onError: (e) => {
      const id = ++idRef.current
      setMessages((m) => [
        ...m,
        {
          id,
          role: 'error',
          text: e instanceof ApiError ? localizeDetail(e.detail) : str.unexpectedError,
        },
      ])
      void qc.invalidateQueries({ queryKey: ['chat-status', courseId] })
    },
  })

  const deleteSession = useMutation({
    mutationFn: (id: string) =>
      api.delete(`/courses/${courseId}/knowledge/chat-sessions/${id}`),
    onSuccess: (_data, id) => {
      setDeleteTarget(null)
      void qc.invalidateQueries({ queryKey: ['chat-sessions', courseId] })
      if (id === selectedId) selectSession(null)
    },
    onError: () => setDeleteTarget(null),
  })

  const composerDisabled =
    statusQ.isPending || !status?.chat_enabled || quotaExhausted || ask.isPending

  const submit = (e: FormEvent) => {
    e.preventDefault()
    const question = input.trim()
    if (!question || ask.isPending) return
    const id = ++idRef.current
    setMessages((m) => [...m, { id, role: 'user', text: question }])
    setInput('')
    ask.mutate(question)
  }

  return (
    <section aria-label={str.chatTitle} className="mt-4">
      <div className="flex items-center justify-between gap-2">
        <h2 className="font-heading text-xl font-bold">{str.chatTitle}</h2>
        <div className="flex gap-2">
          <button
            type="button"
            className="btn-secondary transition-ui rounded-xl px-3 py-1.5 text-sm sm:hidden"
            aria-expanded={sessionsOpen}
            onClick={() => setSessionsOpen((o) => !o)}
          >
            {str.chatSessions}
          </button>
          <button
            type="button"
            className="btn-secondary transition-ui rounded-xl px-3 py-1.5 text-sm"
            disabled={ask.isPending}
            onClick={() => selectSession(null)}
          >
            {str.chatNew}
          </button>
        </div>
      </div>
      <p className="muted-t mt-1 text-sm">{str.chatHint}</p>

      <div className="mt-4 sm:grid sm:grid-cols-[13rem_1fr] sm:gap-4">
        <aside
          aria-label={str.chatSessions}
          className={`${sessionsOpen ? 'block' : 'hidden'} sm:block fixed inset-y-0 start-0 z-40 w-72 overflow-y-auto p-4 shadow-xl sm:static sm:z-auto sm:w-auto sm:overflow-visible sm:p-0 sm:shadow-none`}
          style={{ background: 'var(--surface)' }}
        >
          <h3 className="font-heading text-base font-bold">{str.chatSessions}</h3>
          {sessionsQ.isPending && <div className="skeleton mt-2 h-16 rounded-xl" />}
          {sessionsQ.isError && (
            <p className="muted-t mt-2 text-sm" role="alert">
              {str.unexpectedError}
            </p>
          )}
          {sessionsQ.data?.length === 0 && (
            <p className="muted-t mt-2 text-sm">{str.chatNoSessions}</p>
          )}
          <ul className="mt-2 grid gap-1">
            {sessionsQ.data?.map((s) => (
              <li key={s.id} className="flex items-center gap-1">
                <button
                  type="button"
                  onClick={() => selectSession(s.id)}
                  aria-current={s.id === selectedId ? 'true' : undefined}
                  className={`min-w-0 flex-1 truncate rounded-xl px-3 py-2 text-start text-sm ${
                    s.id === selectedId ? 'btn-primary font-bold' : ''
                  }`}
                >
                  <span dir="auto">{s.title}</span>
                </button>
                <button
                  type="button"
                  aria-label={str.chatDeleteSessionLabel(s.title)}
                  onClick={() => setDeleteTarget(s)}
                  className="btn-secondary transition-ui shrink-0 rounded-xl px-2 py-1.5 text-xs"
                >
                  {str.chatDeleteShort}
                </button>
              </li>
            ))}
          </ul>
        </aside>
        <div className="min-w-0">
          {selectedId && detailQ.isError && (
            <p className="card mt-4 rounded-2xl p-4 text-center" role="alert">
              {detailQ.error instanceof ApiError
                ? localizeDetail(detailQ.error.detail)
                : str.unexpectedError}
            </p>
          )}

      {statusQ.isPending && <div className="skeleton mt-4 h-24 rounded-2xl" />}
      {statusQ.isError && (
        <div className="card mt-4 rounded-2xl p-4 text-center" role="alert">
          <p>{str.unexpectedError}</p>
          <button
            type="button"
            onClick={() => statusQ.refetch()}
            className="btn-secondary transition-ui mt-3 rounded-xl px-4 py-1.5 text-sm"
          >
            {str.retry}
          </button>
        </div>
      )}
      {status && !status.chat_enabled && (
        <p className="card mt-4 rounded-2xl p-4 text-center" role="status">
          {localizeDetail('AI chat is not available yet.')}
        </p>
      )}
      {status?.quota_applies && status.remaining_today != null && !quotaExhausted && (
        <p className="muted-t mt-2 text-xs">{str.chatRemainingToday(status.remaining_today)}</p>
      )}
      {quotaExhausted && (
        <p className="card mt-4 rounded-2xl p-4 text-center" role="status">
          {localizeDetail('Daily chat quota exceeded.')}
        </p>
      )}

      <ul className="mt-4 grid gap-3" aria-label={str.chatTitle}>
        {messages.map((message) => (
          <li
            key={message.id}
            className={`card rounded-2xl p-4 ${message.role === 'user' ? 'me-10' : 'ms-10'}`}
          >
            <p className="muted-t text-xs font-bold">
              {message.role === 'user'
                ? str.chatYou
                : message.role === 'error'
                  ? str.unexpectedError
                  : str.chatAnswer}
            </p>
            <p dir="auto" className="mt-1 whitespace-pre-wrap" role={message.role === 'error' ? 'alert' : undefined}>
              {message.text}
            </p>
            {message.citations && message.citations.length > 0 && (
              <ul className="mt-2 grid gap-1 text-sm">
                {message.citations.map((citation, i) => (
                  <li key={`${citation.lesson_id}-${citation.chunk_index ?? i}`}>
                    <Link
                      to={citationHref(citation)}
                      className="underline"
                    >
                      <span dir="auto">{citation.lesson_title}</span>
                      {citation.page_from != null && (
                        <span dir="ltr">
                          {' '}
                          — {str.formatPages(String(citation.page_from), String(citation.page_to ?? citation.page_from))}
                        </span>
                      )}
                      {citation.start_ms != null && (
                        <span dir="ltr"> — {formatTimestampMs(citation.start_ms)}</span>
                      )}
                      <span className="muted-t ms-2 text-xs">
                        {citation.source_type === 'book' ? str.chatSourceBook : str.chatSourceVoice}
                      </span>
                    </Link>
                  </li>
                ))}
              </ul>
            )}
          </li>
        ))}
      </ul>

      {ask.isPending && (
        <p className="muted-t mt-3 text-sm" role="status">
          {str.chatThinking}
        </p>
      )}

      <form onSubmit={submit} className="mt-4 flex gap-2" aria-busy={ask.isPending}>
        <input
          type="text"
          value={input}
          onChange={(e) => setInput(e.target.value)}
          placeholder={str.chatPlaceholder}
          aria-label={str.chatPlaceholder}
          disabled={composerDisabled}
          className="min-w-0 flex-1 rounded-xl border px-3 py-2"
          style={{ borderColor: 'var(--border)', background: 'var(--surface)' }}
        />
        <button
          type="submit"
          disabled={composerDisabled || !input.trim()}
          className="btn-primary transition-ui rounded-xl px-4 py-2 font-bold"
        >
          {str.chatAsk}
        </button>
      </form>
        </div>
      </div>
      {deleteTarget && (
        <ConfirmDialog
          title={str.chatDeleteTitle}
          message={str.chatDeleteMessage(deleteTarget.title)}
          confirmLabel={str.chatDeleteConfirm}
          busy={deleteSession.isPending}
          onConfirm={() => deleteSession.mutate(deleteTarget.id)}
          onCancel={() => setDeleteTarget(null)}
        />
      )}
    </section>
  )
}
