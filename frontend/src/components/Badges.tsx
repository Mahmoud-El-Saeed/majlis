import type { EnrollmentStatus, LessonStatus, WindowStatus } from '../api/types'
import { enrollmentBadge } from '../features/enrollment/gates'

// Hallmark ticket 02: preview badge scale (badge--accent/warn/danger/neutral)
// replaces the old badge-primary/secondary pills; Arabic labels unchanged.

const enrollmentVariant: Record<EnrollmentStatus, string> = {
  pending: 'badge--warn',
  approved: 'badge--accent',
  rejected: 'badge--danger',
  blocked: 'badge--danger',
}

export function EnrollmentBadge({ status }: { status: EnrollmentStatus }) {
  return <span className={`badge ${enrollmentVariant[status]} transition-ui`}>{enrollmentBadge(status)}</span>
}

const lessonAr: Record<LessonStatus, string> = {
  pending: 'بانتظار',
  processing: 'يُجهّز',
  ready: 'جاهز',
}

const lessonVariant: Record<LessonStatus, string> = {
  pending: 'badge--neutral',
  processing: 'badge--warn',
  ready: 'badge--accent',
}

export function LessonBadge({ status }: { status: LessonStatus }) {
  return <span className={`badge ${lessonVariant[status]} transition-ui`}>{lessonAr[status]}</span>
}

const windowAr: Record<WindowStatus, string> = {
  open: 'مفتوح',
  upcoming: 'لم يبدأ',
  closed: 'مغلق',
}

const windowVariant: Record<WindowStatus, string> = {
  open: 'badge--accent',
  upcoming: 'badge--warn',
  closed: 'badge--neutral',
}

export function WindowBadge({ status }: { status: WindowStatus }) {
  return <span className={`badge ${windowVariant[status]} transition-ui`}>{windowAr[status]}</span>
}
