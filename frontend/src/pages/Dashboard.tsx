import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../api/client'
import { api } from '../api/http'
import { useAuth } from '../features/auth/AuthContext'
import type { DashboardOut } from '../api/types'
import { canViewContent } from '../features/enrollment/gates'
import { dashboardBadge } from '../features/enrollment/gates'
import { matchesArabic } from '../features/courses/helpers'
import { localizeDetail, str } from '../i18n'
import { useToast } from '../components/Toast'
import { Fab } from '../components/Fab'
import { Modal } from '../components/Modal'
import { EnrollmentBadge } from '../components/Badges'
import { enrollmentStatusHint } from '../components/EnrollmentStatusCard'
import { NumberBadge } from '../components/NumberBadge'
import { SearchBox } from '../components/SearchBox'
import emptyCourses from '../assets/empty-courses.svg'
import { fieldCls, fieldStyle } from './Auth'

export function JoinBox({ onJoined, onCancel }: { onJoined: () => void; onCancel?: () => void }) {
  const { toast } = useToast()
  const { user } = useAuth()
  const [code, setCode] = useState('')
  const [displayName, setDisplayName] = useState('')
  const [phone, setPhone] = useState('')
  const [note, setNote] = useState('')
  const [err, setErr] = useState<string | null>(null)
  const [sent, setSent] = useState(false)
  // The account already carries the display name (set at signup, editable in
  // /account) — ask for it only when the account has none yet.
  const accountName = user?.full_name?.trim() || ''
  const effectiveName = accountName || displayName.trim()

  // Ticket 22: collect the optional contact details the API already accepts
  // (phone + note). Empty strings are omitted so the backend stores null.
  const join = useMutation({
    mutationFn: (body: { code: string; display_name: string; phone?: string; note?: string }) =>
      api.post('/enrollments/join', body),
    onSuccess: () => {
      setCode('')
      setPhone('')
      setNote('')
      setErr(null)
      // Preview dialog: in-dialog success panel (تم closes via onJoined);
      // the toast stays as the same feedback in toast form.
      setSent(true)
      toast(str.joinToastSuccess)
    },
    onError: (e) => {
      const msg = e instanceof ApiError ? localizeDetail(e.detail) : 'تعذّر الانضمام'
      setErr(msg)
      if (e instanceof ApiError && e.status === 429) toast(msg)
    },
  })

  if (sent) {
    return (
      <div>
        <p role="status">{str.joinSent}</p>
        <div className="join-dialog__actions">
          <button type="button" onClick={onJoined} className="btn-primary transition-ui">
            {str.joinDone}
          </button>
        </div>
      </div>
    )
  }

  return (
    <form
      noValidate
      onSubmit={(e) => {
        e.preventDefault()
        if (code.trim() === '' || effectiveName === '') {
          setErr(str.missingFields)
          return
        }
        setErr(null)
        const ph = phone.trim()
        const nt = note.trim()
        join.mutate({
          code: code.trim(),
          display_name: effectiveName,
          ...(ph !== '' ? { phone: ph } : {}),
          ...(nt !== '' ? { note: nt } : {}),
        })
      }}
    >
      <p className="mb-3">{str.joinDialogLede}</p>
      <label className="mb-2 block">
        <span className="mb-1 block text-sm">الرمز</span>
        <input
          value={code}
          onChange={(e) => setCode(e.target.value)}
          dir="ltr"
          placeholder="XXXXXXXX"
          className={fieldCls}
          style={fieldStyle}
        />
      </label>
      <p className="field-hint mb-2">{str.joinCodeHint}</p>
      {accountName === '' ? (
        <label className="mb-3 block">
          <span className="mb-1 block text-sm">الاسم المعروض للشيخ</span>
          <input
            value={displayName}
            onChange={(e) => setDisplayName(e.target.value)}
            className={fieldCls}
            style={fieldStyle}
          />
        </label>
      ) : (
        <p className="muted-t mb-3 text-sm">
          ستنضم باسم: <span className="font-bold" dir="auto">{accountName}</span> (غيّره من{' '}
          <Link to="/account" className="underline">
            حسابي
          </Link>
          )
        </p>
      )}
      <label className="mb-2 block">
        <span className="mb-1 block text-sm">{str.joinPhoneLabel}</span>
        <input
          value={phone}
          onChange={(e) => setPhone(e.target.value)}
          dir="ltr"
          placeholder={str.joinPhonePlaceholder}
          className={fieldCls}
          style={fieldStyle}
        />
      </label>
      <label className="mb-3 block">
        <span className="mb-1 block text-sm">{str.joinNoteLabel}</span>
        <textarea
          value={note}
          onChange={(e) => setNote(e.target.value)}
          placeholder={str.joinNotePlaceholder}
          rows={2}
          className={fieldCls}
          style={fieldStyle}
        />
      </label>
        {err && (
          <p role="alert" className="mb-2 text-sm" style={{ color: 'var(--secondary)' }}>
            {err}
          </p>
        )}
        <div className="join-dialog__actions">
          <button type="submit" disabled={join.isPending} className="btn-primary transition-ui">
            {str.joinSubmit}
          </button>
          <button type="button" onClick={onCancel} className="btn-secondary transition-ui">
            {str.cancel}
          </button>
        </div>
      </form>
  )
}

export function DashboardPage() {
  const qc = useQueryClient()
  const [showJoin, setShowJoin] = useState(false)
  const dash = useQuery({
    queryKey: ['dashboard'],
    queryFn: () => api.get<DashboardOut>('/dashboard'),
  })
  const [query, setQuery] = useState('')
  // Numbering = index+1 in the FULL ordered list; filter keeps full-list numbers.
  const numberedItems = (dash.data?.items ?? []).map((it, i) => ({ item: it, n: i + 1 }))
  const visibleItems = numberedItems.filter(({ item: it }) =>
    matchesArabic(`${it.course.title} ${it.course.book_title ?? ''}`, query),
  )

  return (
    <main className="mx-auto w-full max-w-6xl px-4 pt-10 sm:px-6 lg:px-8">
      <div className="page-head">
        <div>
          <h1 className="page-title">{str.myCourses}</h1>
        </div>
      </div>
      {dash.data && dash.data.items.length > 0 && (
        <div className="field-group search-box">
          <SearchBox value={query} onChange={setQuery} placeholder={str.searchCoursesPlaceholder} />
        </div>
      )}
      {query && dash.data && dash.data.items.length > 0 && (
        <p className="muted-t mt-1 text-xs">
          {str.resultCount}: <span dir="ltr">{visibleItems.length}</span>
        </p>
      )}
      <div className="mt-4">
        <section aria-label="الكتب">
          {dash.isPending && <div className="skeleton h-32 rounded-2xl" aria-label="جار التحميل" />}
          {dash.isError && (
            <div className="card rounded-2xl p-5 text-center">
              <p role="alert">تعذّر التحميل</p>
              <button
                type="button"
                onClick={() => dash.refetch()}
                className="btn-secondary transition-ui mt-2 rounded-xl px-4 py-1.5"
              >
                {str.retry}
              </button>
            </div>
          )}
          {dash.data && dash.data.items.length === 0 && (
            <div className="card rounded-2xl p-6 text-center">
              <img src={emptyCourses} alt="لا سلاسل بعد" className="mx-auto mb-3" width={240} />
              <p className="muted-t">لا سلاسل بعد — انضم برمز من الشيخ</p>
            </div>
          )}
          {dash.data && dash.data.items.length > 0 && visibleItems.length === 0 && (
            <p className="search-empty">{str.noResults}</p>
          )}
          <ul className="row-list">
            {visibleItems.map(({ item: it, n }) => (
              <li key={it.course.id}>
                <div className="flex items-start gap-4 row-main">
                  <NumberBadge n={n} />
                  <div className="grow">
                    <div className="flex flex-wrap items-center gap-2">
                      <h2 dir="auto" className="font-heading text-xl font-bold">{it.course.title}</h2>
                      {it.enrollment && !canViewContent(it.enrollment_status) ? (
                        <EnrollmentBadge status={it.enrollment.status} />
                      ) : (
                        <span className="badge badge--accent transition-ui">
                          {dashboardBadge(it.enrollment_status)}
                        </span>
                      )}
                    </div>
                    {it.course.book_title && (
                      <p dir="auto" className="muted small">
                        {str.bookPrefix} {it.course.book_title}
                      </p>
                    )}
                    <p className="muted small num">
                      <span dir="ltr">
                        {it.ready_count} / {it.lesson_count}
                      </span>{' '}
                      دروس جاهزة
                    </p>
                    {!canViewContent(it.enrollment_status) && it.enrollment && (
                      /* Ticket 22: one hint source for the dashboard and the
                         status page — blocked never passes for "awaiting
                         review". */
                      <p className="small mt-2" style={{ color: 'var(--color-ink-2)' }}>
                        {enrollmentStatusHint(it.enrollment.status)}
                      </p>
                    )}
                  </div>
                </div>
                {canViewContent(it.enrollment_status) && (
                  <Link to={`/courses/${it.course.id}`} className="btn-primary btn-sm transition-ui">
                    دخول السلسلة
                  </Link>
                )}
              </li>
            ))}
          </ul>
        </section>
      </div>
      <Fab label={str.joinWithCode} icon="key" expanded onClick={() => setShowJoin(true)} />
      {showJoin && (
        <Modal title={str.joinDialogTitle} onClose={() => setShowJoin(false)} className="join-dialog">
          <JoinBox
            onCancel={() => setShowJoin(false)}
            onJoined={() => {
              qc.invalidateQueries({ queryKey: ['dashboard'] })
              setShowJoin(false)
            }}
          />
        </Modal>
      )}
    </main>
  )
}
