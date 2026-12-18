// Backend contract types (/api/v1). Field names mirror Pydantic schemas exactly.

export type Role = 'admin' | 'teacher' | 'student'
export type EnrollmentStatus = 'pending' | 'approved' | 'rejected' | 'blocked'
export type DashboardEnrollmentStatus = EnrollmentStatus | 'owner' | 'admin'
export type LessonStatus = 'pending' | 'processing' | 'ready'
// Ticket 02: transcription is a second status axis. Media can be ready and
// playable while captions are still processing or have failed.
export type TranscriptionStatus = 'pending' | 'processing' | 'ready' | 'failed'
export type TranscriptionErrorCode =
  | 'transcription_failed'
  | 'transcription_quota_exceeded'
  | 'audio_chunk_too_large'
export type ShowResultMode = 'immediate' | 'after_publish'
export type ExamStatus = 'draft' | 'published'
export type QuestionType = 'mcq' | 'tf' | 'essay'
export type ExamGenerationScope = 'lesson' | 'lessons' | 'course'
export type ExamDifficulty = 'easy' | 'medium' | 'hard'
export type ExamGenerationStatus = 'processing' | 'ready' | 'failed'
export type ExamGenerationErrorCode =
  | 'generation_failed'
  | 'generation_quota_exceeded'
  | 'generation_no_content'
export type WindowStatus = 'open' | 'upcoming' | 'closed'
// Ticket 20: the attempt lifecycle is a closed vocabulary, not free text.
export type AttemptStatus = 'in_progress' | 'submitted'

export type TokenOut = { access_token: string; refresh_token: string; token_type: string }
export type UserOut = {
  id: string
  email: string
  full_name?: string | null
  role: Role
  is_verified: boolean
}

export type CourseOut = {
  id: string
  title: string
  description?: string | null
  book_title?: string | null
  owner_id?: string | null
  created_at?: string | null
}

export type LessonSummaryOut = {
  id: string
  course_id: string
  title: string
  description?: string | null
  lesson_date?: string | null
  pages_from?: number | null
  pages_to?: number | null
  media_type?: string | null
  status: LessonStatus
  transcription_status: TranscriptionStatus
  attachment_count: number
  created_at?: string | null
}

export type LessonOut = LessonSummaryOut & {
  audio_key?: string | null
  transcript_voice?: string | null
  transcript_raw?: string | null
  transcript_book?: string | null
  transcription_error?: TranscriptionErrorCode | null
  captions_version?: number
  can_manage?: boolean
  // Ticket 03 knowledge axes (error codes writers only).
  passage_status?: PassageStatus
  passage_error?: KnowledgeErrorCode | null
  index_status?: IndexStatus
  index_error?: KnowledgeErrorCode | null
  passages_reviewed_at?: string | null
}

export type PassageStatus = 'pending' | 'processing' | 'ready' | 'failed'
export type IndexStatus = PassageStatus
export type KnowledgeErrorCode =
  | 'mapping_failed'
  | 'mapping_quota_exceeded'
  | 'indexing_failed'
  | 'indexing_quota_exceeded'

export type ExplanationLinkOut = {
  segment_id: string
  source: string
  position: number
  start_ms: number
  end_ms: number
  text: string
}
export type BookPassageOut = {
  id: string
  position: number
  text: string
  page_from?: number | null
  page_to?: number | null
  links: ExplanationLinkOut[]
}
export type KnowledgeStatusOut = {
  passage_status: PassageStatus
  passage_error?: KnowledgeErrorCode | null
  index_status: IndexStatus
  index_error?: KnowledgeErrorCode | null
  passages_reviewed_at?: string | null
}
export type BookPassagesOut = KnowledgeStatusOut & { passages: BookPassageOut[] }
export type CitationOut = {
  lesson_id: string
  lesson_title: string
  page_from?: number | null
  page_to?: number | null
  source_type: string
  chunk_index?: number | null
  start_ms?: number | null
  link?: string
}
export type KnowledgeAnswerOut = {
  refused: boolean
  answer?: string | null
  citations: CitationOut[]
  // Ticket 04 Slice 4C: conversation the turn was persisted to.
  session_id?: string | null
}
export type ChatSessionOut = {
  id: string
  title: string
  created_at: string
  updated_at: string
}
export type ChatMessageOut = {
  position: number
  role: 'user' | 'assistant'
  text: string
  refused: boolean
  citations: CitationOut[]
}
export type ChatSessionDetailOut = ChatSessionOut & {
  messages: ChatMessageOut[]
}
export type KnowledgeChatStatusOut = {
  chat_enabled: boolean
  quota_applies: boolean
  daily_limit: number
  used_today: number
  remaining_today?: number | null
}
export type RagEvalResultOut = {
  id: string
  question: string
  answer?: string | null
  refused: boolean
  citations: Array<Record<string, unknown>>
  verdict: string
  note?: string | null
}
export type RagEvalRunOut = {
  id: string
  course_id: string
  created_at: string
  results: RagEvalResultOut[]
}
export type RagLatestEvalOut = {
  gate_status: string
  run?: RagEvalRunOut | null
  stored_pipeline_version?: string | null
  serving_pipeline_version?: string
  effective_status?: string
}

export type CaptionSegmentOut = {
  // Server rows always carry id (ticket 03 links need it); edit payloads omit it.
  id?: string
  start_ms: number
  end_ms: number
  text: string
}
export type CaptionsOut = { status: TranscriptionStatus; segments: CaptionSegmentOut[] }

export type PlayOut = { playback_url: string; expires_in: number }
export type FileOut = { file_url: string; expires_in: number }
export type UploadUrlOut = { upload_url: string; object_key: string; expires_in: number }

export type CodeOut = {
  id: string
  code: string
  code_prefix: string
  max_uses: number
  uses_count: number
  expires_at: string
  created_at: string
}
export type CodeListItem = {
  id: string
  code_prefix: string
  max_uses: number
  uses_count: number
  expires_at: string
  revoked_at?: string | null
  created_by?: string | null
  created_at: string
}
// Ticket 16 fix: the API returns a wrapped object, not a bare array.
export type CodeListOut = { codes: CodeListItem[] }

export type EnrollmentOut = {
  id: string
  course_id: string
  course_title?: string | null
  user_id: string
  code_id?: string | null
  status: EnrollmentStatus
  display_name: string
  phone?: string | null
  note?: string | null
  decided_by?: string | null
  decided_at?: string | null
  created_at: string
  updated_at: string
}
// Ticket 16 fix: the API returns a wrapped object, not a bare array.
export type EnrollmentListOut = { enrollments: EnrollmentOut[] }

export type DashboardItem = {
  course: CourseOut
  enrollment_status: DashboardEnrollmentStatus
  enrollment?: EnrollmentOut | null
  lesson_count: number
  ready_count: number
}
export type DashboardOut = { items: DashboardItem[] }

export type ExamOut = {
  id: string
  course_id: string
  lesson_id?: string | null
  title: string
  description?: string | null
  attempts_limit: number
  duration_minutes?: number | null
  open_at?: string | null
  close_at?: string | null
  pass_score: number
  show_result: ShowResultMode
  status: ExamStatus
}

// Student-safe: never carries correct_index / correct_answer, and never the
// writer-only draft status / any AI-generation marker.
export type StudentExamOut = Omit<ExamOut, 'status'> & {
  attempts_used: number
  attempts_left: number
  window_status: WindowStatus
  has_in_progress: boolean
  last_score?: number | null
}

// Ticket 20: the student-safe read of ONE exam (GET /exams/{id}/student-exam).
// Same projection as the list endpoint plus the question count — never the
// questions themselves, never an answer key.
export type StudentExamDetailOut = StudentExamOut & {
  questions_count: number
}

export type QuestionOut = {
  id: string
  exam_id: string
  type: QuestionType
  prompt: string
  options?: string[] | null
  // Writer-only answer keys (exam detail/preview endpoints, never student paths).
  correct_index?: number | null
  correct_answer?: boolean | null
  max_score: number
  position: number
}

export type ExamDetailOut = ExamOut & { questions: QuestionOut[] }

export type ExamQuestionSpecIn = {
  type: QuestionType
  count: number
  score: number
}

export type ExamGenerationIn = {
  title?: string | null
  scope: ExamGenerationScope
  lesson_ids: string[]
  specs: ExamQuestionSpecIn[]
  difficulty: ExamDifficulty
  example_questions?: string | null
  language?: string
}

export type ExamGenerationOut = {
  id: string
  course_id: string
  status: ExamGenerationStatus
  error?: ExamGenerationErrorCode | null
  exam_id?: string | null
  created_at: string
  completed_at?: string | null
}

export type AttemptAnswerOut = {
  question_id: string
  selected_index?: number | null
  selected_bool?: boolean | null
  text_answer?: string | null
  awarded_score?: number | null
  is_correct?: boolean | null
  needs_grading: boolean
  feedback?: string | null
}

export type AttemptQuestionOut = {
  id: string
  type: QuestionType
  prompt: string
  options?: string[] | null
  max_score: number
  position: number
}

export type AttemptOut = {
  id: string
  exam_id: string
  course_id: string
  student_id: string
  status: AttemptStatus
  started_at: string
  expires_at?: string | null
  submitted_at?: string | null
  score?: number | null
  max_score: number
  is_published: boolean
  is_late: boolean
  questions: AttemptQuestionOut[]
  answers: AttemptAnswerOut[]
}

export type GradebookAnswerOut = {
  question_id: string
  question_type: string
  question_prompt: string
  question_max: number
  awarded_score: number
  needs_grading: boolean
  feedback?: string | null
}

// Ticket 16 fix: mirrors the backend per-attempt projection exactly.
export type GradebookRowOut = {
  attempt_id: string
  exam_id: string
  exam_title: string
  student_id: string
  student_email: string
  student_name: string
  status: string
  score?: number | null
  max_score: number
  is_published: boolean
  is_late: boolean
  submitted_at?: string | null
  answers: GradebookAnswerOut[]
}

export type InviteStatus = 'active' | 'used' | 'revoked' | 'expired'

export type InviteOut = {
  id: string
  email: string
  status: InviteStatus
  expires_at: string
  used_at?: string | null
  revoked_at?: string | null
  created_at: string
}

export type InviteLookupOut = {
  email: string
  status: InviteStatus
}

export type InviteRevokeOut = {
  id: string
  email: string
  revoked_at: string
}

export type AttachmentOut = {
  id: string
  lesson_id: string
  title: string
  description?: string | null
  file_key?: string | null
  content_type?: string | null
  has_file: boolean
  created_at: string
}

export type CourseAttachmentOut = {
  id: string
  course_id: string
  title: string
  description?: string | null
  file_key?: string | null
  content_type?: string | null
  size_bytes?: number | null
  has_file: boolean
  is_main_book: boolean
  created_at: string
}

// Ticket 01: key vault. The backend never sends a decrypted key — only the
// last four characters of the plaintext, stored at add/rotate time.
export type LlmProvider = 'groq' | 'openrouter' | 'gemini' | 'experientiallabs'
export type LlmOutcome =
  | 'success'
  | 'rate_limited'
  | 'provider_error'
  | 'client_error'
  | 'network_error'
  | 'skipped_cooldown'
  | 'skipped_quota'
export type LlmPurpose =
  | 'test'
  | 'generation'
  | 'embedding'
  | 'transcription'
  | 'correction'
  | 'chat_grade'

export type LlmKeyOut = {
  id: string
  provider: LlmProvider
  key_hint: string
  weight: number
  is_active: boolean
  quota: number | null
  last_used_at?: string | null
  cooldown_until?: string | null
  created_at: string
}
export type LlmKeyListOut = { keys: LlmKeyOut[] }

export type LlmTestOut = {
  ok: boolean
  call_id: string
  provider: LlmProvider
  key_hint: string | null
  model: string | null
  outcome: LlmOutcome | null
  latency_ms: number | null
  tokens_in: number | null
  tokens_out: number | null
  error: string | null
  skipped: Array<{
    key_id: string
    key_hint: string
    outcome: LlmOutcome
    latency_ms: number | null
    error: string | null
  }>
}

export type LlmUsageOut = {
  id: string
  call_id: string
  key_id: string | null
  provider: LlmProvider
  model: string
  purpose: LlmPurpose
  outcome: LlmOutcome
  tokens_in: number | null
  tokens_out: number | null
  latency_ms: number | null
  error: string | null
  created_at: string
}
export type LlmUsageListOut = { entries: LlmUsageOut[] }
