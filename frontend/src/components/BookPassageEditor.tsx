import { useEffect, useMemo, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../api/client'
import { api } from '../api/http'
import type { BookPassagesOut, CaptionSegmentOut, LessonOut } from '../api/types'
import {
  indexStatusAr,
  knowledgeErrorText,
  localizeDetail,
  passageStatusAr,
  str,
} from '../i18n'
import { useToast } from './Toast'

function formatMmSs(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000))
  return `${String(Math.floor(total / 60)).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`
}

/** Writer-only panel (ticket 03): generate Book passages, review the
 *  proposed Explanation links, then save — saving marks the set reviewed
 *  and enqueues reindexing. */
export function BookPassageEditor({ lesson }: { lesson: LessonOut }) {
  const qc = useQueryClient()
  const { toast } = useToast()
  const lessonId = lesson.id
  const passages = useQuery({
    queryKey: ['book-passages', lessonId],
    queryFn: () => api.get<BookPassagesOut>(`/lessons/${lessonId}/book-passages`),
    retry: false,
    refetchInterval: (query) => {
      const data = query.state.data
      return data &&
        (data.passage_status === 'processing' || data.index_status === 'processing')
        ? 3000
        : false
    },
  })
  const captions = useQuery({
    queryKey: ['captions-manage', lessonId],
    queryFn: () => api.get<{ segments: CaptionSegmentOut[] }>(
      `/lessons/${lessonId}/captions`,
    ),
    enabled: lesson.transcription_status === 'ready',
    retry: false,
  })

  const [draft, setDraft] = useState<Record<string, string[]>>({})
  useEffect(() => {
    if (!passages.data) return
    const next: Record<string, string[]> = {}
    for (const passage of passages.data.passages) {
      next[passage.id] = passage.links.map((link) => link.segment_id)
    }
    setDraft(next)
  }, [passages.data])

  const invalidate = () => {
    qc.invalidateQueries({ queryKey: ['book-passages', lessonId] })
    qc.invalidateQueries({ queryKey: ['lesson-manage', lessonId] })
  }

  const generate = useMutation({
    mutationFn: () =>
      api.post(`/lessons/${lessonId}/book-passages/generate`, {}),
    onSuccess: invalidate,
    onError: (e) =>
      toast(e instanceof ApiError ? localizeDetail(e.detail) : str.bookPassageFailed),
  })

  const save = useMutation({
    mutationFn: (links: Array<{ passage_id: string; segment_id: string }>) =>
      api.put<BookPassagesOut>(`/lessons/${lessonId}/explanation-links`, { links }),
    onSuccess: () => {
      toast(str.bookPassagesSaved)
      invalidate()
    },
    onError: (e) =>
      toast(e instanceof ApiError ? localizeDetail(e.detail) : str.unexpectedError),
  })

  const segmentLabel = useMemo(() => {
    const map = new Map<string, CaptionSegmentOut>()
    for (const seg of captions.data?.segments ?? []) {
      if (seg.id) map.set(seg.id, seg)
    }
    return map
  }, [captions.data])

  const [pickers, setPickers] = useState<Record<string, string>>({})

  const data = passages.data
  const busy =
    data?.passage_status === 'processing' || generate.isPending || save.isPending

  const submitSave = () => {
    const links: Array<{ passage_id: string; segment_id: string }> = []
    for (const passage of data?.passages ?? []) {
      for (const segmentId of draft[passage.id] ?? []) {
        links.push({ passage_id: passage.id, segment_id: segmentId })
      }
    }
    save.mutate(links)
  }

  return (
    <div className="grid gap-3">
      <p className="muted-t text-sm">{str.bookPassagesHint}</p>
      <div className="flex flex-wrap items-center gap-2 text-sm" aria-live="polite">
        <span>
          {str.lessons}: {passageStatusAr(data?.passage_status ?? lesson.passage_status)}
        </span>
        <span aria-hidden="true">•</span>
        <span>{indexStatusAr(data?.index_status ?? lesson.index_status)}</span>
        {(data?.passage_error ?? lesson.passage_error) && (
          <span role="alert" style={{ color: 'var(--secondary)' }}>
            {knowledgeErrorText(data?.passage_error ?? lesson.passage_error)}
          </span>
        )}
        {(data?.index_error ?? lesson.index_error) && (
          <span role="alert" style={{ color: 'var(--secondary)' }}>
            {knowledgeErrorText(data?.index_error ?? lesson.index_error)}
          </span>
        )}
      </div>
      {!data?.passages_reviewed_at && (data?.passages.length ?? 0) > 0 && (
        <p className="muted-t text-sm" role="status">
          {str.bookPassagesStale}
        </p>
      )}
      <div>
        <button
          type="button"
          className="btn-primary transition-ui clickable rounded-xl border px-4 py-1.5 text-sm"
          disabled={busy}
          onClick={() => generate.mutate()}
        >
          {(data?.passages.length ?? 0) > 0
            ? str.bookPassagesRegenerate
            : str.bookPassagesGenerate}
        </button>
      </div>
      {(data?.passages.length ?? 0) === 0 ? (
        <p className="muted-t text-sm">{str.bookPassagesEmpty}</p>
      ) : (
        <>
          {(data?.passages ?? []).map((passage) => {
            const linked = draft[passage.id] ?? []
            const picked = pickers[passage.id] ?? ''
            return (
              <div
                key={passage.id}
                className="grid gap-2 rounded-xl border p-3"
                style={{ borderColor: 'var(--border)' }}
              >
                <div className="flex flex-wrap items-center gap-2 text-xs">
                  <span className="font-bold">#{passage.position + 1}</span>
                  {(passage.page_from ?? passage.page_to) && (
                    <span>
                      {str.bookPassagePages}:{' '}
                      <span dir="ltr">
                        {passage.page_from ?? '—'}–{passage.page_to ?? '—'}
                      </span>
                    </span>
                  )}
                </div>
                <p dir="auto" className="text-sm whitespace-pre-wrap">
                  {passage.text}
                </p>
                <p className="text-xs font-bold">{str.bookPassageLinked}</p>
                {linked.length === 0 ? (
                  <p className="muted-t text-xs">{str.bookPassageNoLinks}</p>
                ) : (
                  <ul className="grid gap-1">
                    {linked.map((segmentId) => {
                      const seg = segmentLabel.get(segmentId)
                      return (
                        <li
                          key={segmentId}
                          className="flex items-center gap-2 rounded-lg border px-2 py-1 text-xs"
                          style={{ borderColor: 'var(--border)' }}
                        >
                          <span dir="ltr" className="tabular-nums">
                            {seg ? formatMmSs(seg.start_ms) : segmentId.slice(0, 8)}
                          </span>
                          <span dir="auto" className="min-w-0 flex-1 truncate">
                            {seg?.text ?? ''}
                          </span>
                          <button
                            type="button"
                            className="clickable rounded px-1"
                            aria-label={`${str.captionRemove} ${formatMmSs(seg?.start_ms ?? 0)}`}
                            onClick={() =>
                              setDraft((current) => ({
                                ...current,
                                [passage.id]: (current[passage.id] ?? []).filter(
                                  (id) => id !== segmentId,
                                ),
                              }))
                            }
                          >
                            ✕
                          </button>
                        </li>
                      )
                    })}
                  </ul>
                )}
                <div className="flex flex-wrap items-center gap-2">
                  <label className="text-xs">
                    <span className="mb-1 block">{str.bookPassageAddLink}</span>
                    <select
                      className="rounded-lg border px-2 py-1 text-xs"
                      style={{ borderColor: 'var(--border)', background: 'var(--surface)' }}
                      value={picked}
                      aria-label={`${str.bookPassageAddLink} ${passage.position + 1}`}
                      onChange={(e) =>
                        setPickers((c) => ({ ...c, [passage.id]: e.target.value }))
                      }
                    >
                      <option value="">—</option>
                      {(captions.data?.segments ?? [])
                        .filter((seg) => seg.id)
                        .map((seg) => (
                          <option
                            key={seg.id}
                            value={seg.id}
                            disabled={linked.includes(seg.id ?? '')}
                          >
                            {formatMmSs(seg.start_ms)} — {seg.text.slice(0, 40)}
                          </option>
                        ))}
                    </select>
                  </label>
                  <button
                    type="button"
                    className="clickable mt-4 rounded-lg border px-2 py-1 text-xs"
                    style={{ borderColor: 'var(--border)' }}
                    disabled={!picked || linked.includes(picked)}
                    onClick={() => {
                      setDraft((c) => ({
                        ...c,
                        [passage.id]: [...(c[passage.id] ?? []), picked],
                      }))
                      setPickers((c) => ({ ...c, [passage.id]: '' }))
                    }}
                  >
                    + {str.bookPassageAddLink}
                  </button>
                </div>
              </div>
            )
          })}
          <button
            type="button"
            className="btn-primary transition-ui clickable rounded-xl border px-4 py-1.5 text-sm"
            disabled={save.isPending}
            onClick={submitSave}
          >
            {str.bookPassageSaveReview}
          </button>
        </>
      )}
    </div>
  )
}
