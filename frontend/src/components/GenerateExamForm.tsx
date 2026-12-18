import { useEffect, useRef, useState } from 'react'
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { ApiError } from '../api/client'
import { api } from '../api/http'
import type {
  ExamDifficulty,
  ExamGenerationIn,
  ExamGenerationOut,
  ExamGenerationScope,
  LessonSummaryOut,
  QuestionType,
} from '../api/types'
import { generationErrorAr, localizeDetail, str } from '../i18n'
import { btnPrimary, fieldCls, fieldStyle } from '../pages/Auth'

type TypeConfig = { count: string; score: string }

const INITIAL_TYPES: Record<QuestionType, TypeConfig> = {
  mcq: { count: '5', score: '2' },
  tf: { count: '3', score: '1' },
  essay: { count: '1', score: '5' },
}

const TYPE_LABELS: Record<QuestionType, string> = {
  mcq: str.examTypeMcq,
  tf: str.examTypeTf,
  essay: str.examTypeEssay,
}

// Mirrors backend EXAM_GENERATION_MAX_QUESTIONS default; the server remains
// authoritative if the deployment overrides it.
const MAX_GENERATION_QUESTIONS = 50

export function GenerateExamForm({
  courseId,
  onReady,
  onClose,
}: {
  courseId: string
  onReady: (examId: string) => void
  onClose: () => void
}) {
  const qc = useQueryClient()
  const handled = useRef<string | null>(null)
  const [title, setTitle] = useState('')
  const [scope, setScope] = useState<ExamGenerationScope>('course')
  const [lessonIds, setLessonIds] = useState<string[]>([])
  const [types, setTypes] = useState<Record<QuestionType, TypeConfig>>(INITIAL_TYPES)
  const [difficulty, setDifficulty] = useState<ExamDifficulty>('medium')
  const [language, setLanguage] = useState('ar')
  const [examples, setExamples] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [generationId, setGenerationId] = useState<string | null>(null)

  const lessons = useQuery({
    queryKey: ['lessons-manage', courseId],
    queryFn: () => api.get<LessonSummaryOut[]>(`/courses/${courseId}/lessons`),
  })

  const handleFinished = (result: ExamGenerationOut) => {
    if (result.status === 'ready' && result.exam_id) {
      if (handled.current === result.id) return
      handled.current = result.id
      qc.invalidateQueries({ queryKey: ['exams-manage', courseId] })
      onReady(result.exam_id)
      return
    }
    if (result.status === 'failed') {
      setGenerationId(null)
      setError(generationErrorAr(result.error))
    }
  }

  const poll = useQuery({
    queryKey: ['exam-generation', generationId],
    queryFn: () =>
      api.get<ExamGenerationOut>(
        `/courses/${courseId}/exams/generations/${generationId}`,
      ),
    enabled: Boolean(generationId),
    refetchInterval: (query) =>
      query.state.data?.status === 'processing' ? 1000 : false,
  })

  useEffect(() => {
    if (poll.data) handleFinished(poll.data)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [poll.data])

  const generate = useMutation({
    mutationFn: (body: ExamGenerationIn) =>
      api.post<ExamGenerationOut>(`/courses/${courseId}/exams/generate`, body),
    onSuccess: (result) => {
      setError(null)
      if (result.status === 'processing') {
        setGenerationId(result.id)
      } else {
        handleFinished(result)
      }
    },
    onError: (e) => {
      setError(e instanceof ApiError ? localizeDetail(e.detail) : str.examGeneratingRetry)
    },
  })

  const setType = (type: QuestionType, field: keyof TypeConfig, value: string) => {
    setTypes((current) => ({
      ...current,
      [type]: { ...current[type], [field]: value },
    }))
  }

  const toggleLesson = (lessonId: string) => {
    setLessonIds((current) =>
      current.includes(lessonId)
        ? current.filter((id) => id !== lessonId)
        : [...current, lessonId],
    )
  }

  const submit = () => {
    setError(null)
    const specs: ExamGenerationIn['specs'] = []
    for (const type of Object.keys(types) as QuestionType[]) {
      const count = Number(types[type].count.trim())
      const score = Number(types[type].score.trim())
      if (
        !Number.isInteger(count) ||
        count < 0 ||
        count > MAX_GENERATION_QUESTIONS
      ) {
        setError(str.examGenerationInvalidCount)
        return
      }
      if (!Number.isInteger(score) || score <= 0) {
        setError(str.examGenerationInvalidScore)
        return
      }
      if (count > 0) specs.push({ type, count, score })
    }
    if (!specs.length) {
      setError(str.examGenerationNeedsSpec)
      return
    }
    if (scope !== 'course' && lessonIds.length === 0) {
      setError(str.examGenerationNeedsLesson)
      return
    }
    if (scope === 'lesson' && lessonIds.length !== 1) {
      setError(str.examGenerationNeedsLesson)
      return
    }
    const body: ExamGenerationIn = {
      title: title.trim() || null,
      scope,
      lesson_ids: scope === 'course' ? [] : lessonIds,
      specs,
      difficulty,
      example_questions: examples.trim() || null,
      language,
    }
    generate.mutate(body)
  }

  const busy = generate.isPending || Boolean(generationId)

  return (
    <form
      className="grid gap-3"
      onSubmit={(e) => {
        e.preventDefault()
        submit()
      }}
    >
      <p className="muted-t text-sm">{str.examGenerateHint}</p>
      <label>
        <span className="mb-1 block text-sm">{str.examTitleOptional}</span>
        <input
          value={title}
          onChange={(e) => setTitle(e.target.value)}
          maxLength={200}
          className={fieldCls}
          style={fieldStyle}
        />
      </label>

      <label>
        <span className="mb-1 block text-sm">{str.examScope}</span>
        <select
          value={scope}
          onChange={(e) => {
            const next = e.target.value as ExamGenerationScope
            setScope(next)
            setLessonIds([])
          }}
          className={fieldCls}
          style={fieldStyle}
        >
          <option value="lesson">{str.examScopeLesson}</option>
          <option value="lessons">{str.examScopeLessons}</option>
          <option value="course">{str.examScopeCourse}</option>
        </select>
      </label>

      {scope !== 'course' && (
        <fieldset className="card rounded-xl p-3">
          <legend className="px-1 text-sm">
            {scope === 'lesson' ? str.examSelectLesson : str.examSelectLessons}
          </legend>
          {(lessons.data ?? []).length === 0 ? (
            <p className="muted-t text-sm">{str.examNoLessons}</p>
          ) : scope === 'lesson' ? (
            <select
              aria-label={str.examSelectLesson}
              value={lessonIds[0] ?? ''}
              onChange={(e) => setLessonIds(e.target.value ? [e.target.value] : [])}
              className={fieldCls}
              style={fieldStyle}
            >
              <option value="">{str.examSelectLesson}</option>
              {(lessons.data ?? []).map((lesson) => (
                <option key={lesson.id} value={lesson.id}>
                  {lesson.title}
                </option>
              ))}
            </select>
          ) : (
            <div className="grid gap-1">
              {(lessons.data ?? []).map((lesson) => (
                <label key={lesson.id} className="flex items-center gap-2 text-sm">
                  <input
                    type="checkbox"
                    checked={lessonIds.includes(lesson.id)}
                    onChange={() => toggleLesson(lesson.id)}
                  />
                  <span dir="auto">{lesson.title}</span>
                </label>
              ))}
            </div>
          )}
        </fieldset>
      )}

      <fieldset className="card rounded-xl p-3">
        <legend className="px-1 text-sm">{str.examQuestionTypes}</legend>
        <div className="grid gap-2">
          {(Object.keys(TYPE_LABELS) as QuestionType[]).map((type) => (
            <div key={type} className="grid grid-cols-[1fr_6rem_7rem] items-end gap-2">
              <span className="text-sm">{TYPE_LABELS[type]}</span>
              <label>
                <span className="mb-1 block text-xs">{str.examCountLabel}</span>
                <input
                  aria-label={`${TYPE_LABELS[type]} — ${str.examCountLabel}`}
                  value={types[type].count}
                  onChange={(e) => setType(type, 'count', e.target.value)}
                  dir="ltr"
                  inputMode="numeric"
                  className={fieldCls}
                  style={fieldStyle}
                />
              </label>
              <label>
                <span className="mb-1 block text-xs">{str.examScoreLabel}</span>
                <input
                  aria-label={`${TYPE_LABELS[type]} — ${str.examScoreLabel}`}
                  value={types[type].score}
                  onChange={(e) => setType(type, 'score', e.target.value)}
                  dir="ltr"
                  inputMode="numeric"
                  className={fieldCls}
                  style={fieldStyle}
                />
              </label>
            </div>
          ))}
        </div>
      </fieldset>

      <div className="grid grid-cols-2 gap-2">
        <label>
          <span className="mb-1 block text-sm">{str.examDifficulty}</span>
          <select
            value={difficulty}
            onChange={(e) => setDifficulty(e.target.value as ExamDifficulty)}
            className={fieldCls}
            style={fieldStyle}
          >
            <option value="easy">{str.examDifficultyEasy}</option>
            <option value="medium">{str.examDifficultyMedium}</option>
            <option value="hard">{str.examDifficultyHard}</option>
          </select>
        </label>
        <label>
          <span className="mb-1 block text-sm">{str.examLanguage}</span>
          <select
            value={language}
            onChange={(e) => setLanguage(e.target.value)}
            className={fieldCls}
            style={fieldStyle}
          >
            <option value="ar">{str.examLanguageArabic}</option>
            <option value="en">{str.examLanguageEnglish}</option>
          </select>
        </label>
      </div>

      <label>
        <span className="mb-1 block text-sm">{str.examExampleQuestions}</span>
        <textarea
          value={examples}
          onChange={(e) => setExamples(e.target.value)}
          rows={3}
          maxLength={4000}
          placeholder={str.examExamplePlaceholder}
          dir="auto"
          className={fieldCls}
          style={fieldStyle}
        />
      </label>

      {generationId && poll.data?.status !== 'failed' && (
        <p role="status" className="muted-t text-sm">
          {str.examGenerating}
        </p>
      )}
      {error && (
        <p role="alert" className="text-sm" style={{ color: 'var(--secondary)' }}>
          {error}
        </p>
      )}
      <div className="flex gap-2">
        <button type="submit" disabled={busy} className={btnPrimary}>
          {busy ? str.examGenerating : str.examGenerateSubmit}
        </button>
        <button
          type="button"
          onClick={onClose}
          disabled={busy}
          className="transition-ui clickable rounded-xl border px-4 py-2 font-bold disabled:opacity-40"
          style={{ borderColor: 'var(--border)' }}
        >
          {str.cancel}
        </button>
      </div>
    </form>
  )
}
