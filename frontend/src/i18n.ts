// Arabic-first strings. Backend messages stay English; map them here.
// RTL only — codes/numbers/timers use dir="ltr" inline in components.
import type { InviteStatus } from './api/types'
import details from './i18n/details.json'

export const str = {
  appName: 'مجلس',
  tagline: 'الحلقة الخاصة',
  night: 'ليلي',
  day: 'نهاري',
  login: 'تسجيل الدخول',
  signup: 'حساب جديد',
  logout: 'خروج',
  email: 'البريد الإلكتروني',
  password: 'كلمة المرور',
  passwordMinLabel: 'كلمة المرور (8+ أحرف)',
  fullName: 'الاسم الكامل',
  verify: 'تفعيل الحساب',
  reset: 'استعادة كلمة المرور',
  joinWithCode: 'انضم برمز السلسلة',
  joinPlaceholder: 'أدخل رمز السلسلة',
  join: 'انضم',
  myCourses: 'سلاسلي',
  lessons: 'الدروس',
  exams: 'الاختبارات',
  lessonExam: 'اختبار الدرس',
  gradebook: 'سجل الدرجات',
  vault: 'مخزن المفاتيح',
  admin: 'الإدارة',
  menu: 'القائمة',
  teacher: 'المعلم',
  student: 'الطالب',
  approve: 'قبول',
  reject: 'رفض',
  block: 'حظر',
  unblock: 'فك الحظر',
  copyOnce: 'انسخ الرمز الآن — لن يظهر مجددًا',
  copy: 'نسخ',
  copied: 'تم النسخ',
  retry: 'إعادة المحاولة',
  retryFreshUrl: 'رابط جديد وإعادة المحاولة',
  play: 'تشغيل',
  pause: 'إيقاف مؤقت',
  submit: 'تسليم',
  publish: 'نشر',
  exportCsv: 'تصدير CSV',
  busy: 'الذكاء الاصطناعي مشغول — حاول لاحقًا',  quota: 'الاستعلامات اليومية',
  stubNote: 'واجهة تجريبية — تُفعّل بعد بناء الواجهة الخلفية',
  notFound: 'غير موجود (404)',
  // The last resort when the backend sent something we do not know. It never
  // says "try again": an unknown failure is not necessarily retryable, and a
  // retry hint on a deterministic failure sends the user in circles.
  unexpectedError: 'تعذّر إتمام الطلب',
  search: 'بحث',
  clearSearch: 'مسح البحث',
  noResults: 'لا نتائج مطابقة',
  resultCount: 'عدد النتائج',
  itemNumber: 'رقم',
  lessonNumber: 'الدرس رقم',
  // Ticket 17 tactile strings.
  saveIdle: 'حفظ',
  saveBusy: 'جارٍ الحفظ…',
  saveDone: 'تم الحفظ',
  holdHint: 'اضغط مطولًا للتأكيد',
  // Ticket 19: the hold button's idle label now names the hold explicitly
  // (`اضغط مطولًا — {label}`) so a plain click rolling back is unmissable.
  holdConfirmLabel: (label: string): string => `اضغط مطولًا — ${label}`,
  holding: 'استمر بالضغط…',
  holdDone: 'تم التنفيذ',
  undoAutoClose: 'تُغلق هذه الرسالة تلقائيًا خلال ٥ ثوانٍ',
  cancel: 'إلغاء',
  dropHint: 'اسحب الملف هنا أو انقر للاختيار',
  chosenFile: 'الملف المختار:',
  pdfFileLabel: 'ملف PDF (أقصى 100MB)',
  ok: 'حسنًا',
  createLesson: 'إنشاء الدرس',
  creatingLesson: 'جارٍ الإنشاء…',
  // Ticket 18 auth hardening.
  missingFields: 'يرجى ملء جميع الحقول المطلوبة',
  passwordMin: 'كلمة المرور 8 أحرف على الأقل',
  passwordMismatch: 'كلمتا المرور غير متطابقتين',
  confirmPassword: 'تأكيد كلمة المرور',
  tokenReadonlyHint: 'رمز الدعوة من الرابط — لا حاجة لتعديله',
  pwStrength: 'قوة كلمة المرور',
  pwWeak: 'ضعيفة',
  pwFair: 'متوسطة',
  pwGood: 'جيدة',
  pwStrong: 'قوية',
  pwTip: 'استخدم 12+ حرفًا مع كبير وصغير وأرقام ورموز',
  upload: 'رفع',
  uploadingNow: 'جارٍ الرفع…',
  uploadDone: 'تم الرفع',
  addAndUpload: 'إضافة ورفع',
  // Ticket 19 cassette volume.
  volume: 'مستوى الصوت',
  mute: 'كتم الصوت',
  unmute: 'إلغاء الكتم',
  // Ticket 24: lesson position resume + basic navigation.
  skipBack: 'رجوع 10 ثوانٍ',
  skipForward: 'تقدم 10 ثوانٍ',
  playbackSpeed: 'سرعة التشغيل',
  showPassword: 'إظهار كلمة المرور',
  hidePassword: 'إخفاء كلمة المرور',
  // Hallmark ticket 01 (shell + auth surfaces): brand lockup, auth card
  // ledes, password-toggle short labels, and the sign-up note below the card.
  appNameLatin: 'MAJLIS',
  loginWelcome: 'أهلًا بعودتك',
  loginLede: 'أدخل بريدك الإلكتروني وكلمة المرور للوصول إلى حلقتك.',
  forgotPassword: 'نسيت كلمة المرور؟',
  signupLede: 'أدخل بياناتك لإنشاء حسابك، ثم فعّل بريدك الإلكتروني.',
  signupNote:
    'مجلس يجمع الشيخ وطلبته في حلقة دراسية خاصة: الدروس والمرفقات والاختبارات والمتابعة في مكان واحد، بعيدًا عن تشتت مجموعات المحادثة.',
  verifyLede: 'أدخل الرمز الموجود في الرسالة لإكمال تفعيل حسابك.',
  verifySentTo: 'أرسلنا رمز التفعيل إلى',
  verifyTokenPlaceholder: 'أدخل رمز التفعيل',
  resetLede: 'أدخل بريدك الإلكتروني وسنرسل لك رابط إعادة التعيين.',
  resetSendLink: 'إرسال رابط الاستعادة',
  newPasswordTitle: 'كلمة مرور جديدة',
  inviteTitle: 'قبول الدعوة',
  inviteLede: 'أكمل بيانات حسابك لقبول الدعوة وإنشاء حساب المعلم.',
  inviteDirectedTo: 'هذه الدعوة موجّهة إلى',
  inviteSubmit: 'قبول الدعوة وإنشاء الحساب',
  noAccountYet: 'ليس لديك حساب؟',
  hasAccount: 'لديك حساب بالفعل؟',
  rememberedPassword: 'تذكرت كلمة المرور؟',
  hasVerifiedAccount: 'لديك حساب مفعّل؟',
  showPasswordShort: 'إظهار',
  hidePasswordShort: 'إخفاء',
  emailPlaceholder: 'name@example.com',
  fullNamePlaceholder: 'اسمك كما تعرفه',
  // Ticket 24: per-surface search placeholders (no call-site literals —
  // one owner for all search copy; SearchBox requires one at every call).
  searchCoursesPlaceholder: 'ابحث في سلاسلك…',
  searchLessonsPlaceholder: 'ابحث في الدروس…',
  searchExamsPlaceholder: 'ابحث في الاختبارات…',
  searchCodesPlaceholder: 'ابحث في الرموز…',
  searchPendingPlaceholder: 'ابحث في الطلبات…',
  searchStudentsPlaceholder: 'ابحث عن طالب…',
  formatPages: (from: string, to: string): string => `صفحات ${from} – ${to}`,
  // Ticket 19 codes repair: generate-form knobs + unblock-restore message.
  // Server defaults (50 uses / 7 days from CODE_DEFAULT_* in config.py) are
  // NOT exposed by any endpoint, so the placeholders below hardcode them —
  // update here if the backend defaults ever change.
  codeMaxUses: 'الحد الأقصى للاستخدامات',
  codeExpiryDays: 'مدة الصلاحية (بالأيام)',
  codeGenerateHint: 'فارغ = الافتراضي (50 استخدامًا، 7 أيام) — 0 أيام يعني منتهيًا فورًا',
  codeUsesInvalid: 'عدد الاستخدامات: عدد صحيح من 1 إلى 1000',
  codeDaysInvalid: 'عدد الأيام: عدد صحيح من 0 إلى 365',
  unblockRestores: (name: string): string =>
    `سيستعيد «${name}» وصوله السابق فورًا دون الحاجة لرمز جديد.`,
  // Ticket 19 lesson-manage redesign (LESSON-MANAGE stream): collapsible
  // info form + audio summary + attachment cards. Values match the
  // previously hardcoded Arabic so UI text stays byte-identical.
  expandInfo: 'توسيع بيانات الدرس',
  collapseInfo: 'طي بيانات الدرس',
  openFile: 'فتح',
  replaceFile: 'استبدال',
  deleteFile: 'حذف',
  // Ticket 20: the exam-taking flow (intro card, recovery, history). Shared
  // by the course exam card, the exam page and the attempts history page.
  resumeExam: 'متابعة الاختبار',
  enterExam: 'دخول الاختبار',
  myAttempts: 'محاولاتي',
  inProgress: 'قيد الأداء',
  submitted: 'تم التسليم',
  awaitingGrading: 'بانتظار التصحيح',
  awaitingPublish: 'بانتظار النشر',
  noAttempts: 'لا توجد محاولات بعد',
  backToCourse: 'عودة إلى السلسلة',
  examNotFound: 'الاختبار غير موجود',
  examNoDescription: 'لا يوجد وصف لهذا الاختبار',
  loadingExam: 'جار تحميل الاختبار',
  resume: 'متابعة',
  attemptsExhausted: 'نفدت محاولاتك',
  startAttempt: 'بدء المحاولة',
  // Ticket 20: the states around the exam card.
  examLoadFailed: 'تعذّر تحميل الاختبار',
  examNotOpenYet: 'لم يبدأ الاختبار بعد',
  examWindowClosed: 'انتهى وقت الاختبار',
  examStartFailed: 'تعذّر بدء المحاولة',
  examSubmitFailed: 'تعذّر التسليم',
  examAttemptsFailed: 'تعذّر تحميل المحاولات',
  examAutosaveFailed: 'تعذّر الحفظ التلقائي — ستُحفظ إجاباتك عند التسليم',
  examScore: (score: number | string, max: number | string): string => `الدرجة ${score} / ${max}`,
  // Ticket 20: labels that used to be inline in the exam page.
  examDurationLabel: 'المدة',
  examQuestionsLabel: 'الأسئلة',
  examYourAttemptsLabel: 'محاولاتك',
  examMinutesUnit: 'دقيقة',
  examTrue: 'صح',
  examFalse: 'خطأ',
  examReview: 'مراجعة',
  examAnswerPrompt: (max: number | string): string => `إجابتك (الدرجة العظمى ${max})`,
  examTeacherNote: 'ملاحظة المعلم:',
  examConfirmTitle: 'تأكيد التسليم',
  examConfirmBody: 'لن تتمكن من التعديل بعد التسليم — راجع إجاباتك أولًا.',
  examConfirmSubmit: 'تأكيد التسليم',
  examTimeLeft: 'الوقت المتبقي',
  examTimeUp: 'انتهى وقت المحاولة — لم يعد التعديل ممكنًا',
  // Ticket 22: per-enrollment status hints (dashboard cards + the dedicated
  // direct-navigation status page). Blocked never passes for "awaiting
  // review", and rejected points at re-applying with a new code.
  enrollmentPendingHint: 'طلبك بانتظار مراجعة الشيخ — ستصلك النتيجة عند القبول.',
  enrollmentRejectedHint: 'طلبك مرفوض — يمكنك التقديم مجددًا برمز جديد من لوحتك.',
  enrollmentBlockedHint: 'تم حظرك من هذه السلسلة؛ لا يمكنك إعادة الانضمام إليها.',
  goToDashboard: 'إلى لوحتك',
  // Ticket 22: the direct-route membership check failing is surfaced, never
  // a silent 403 — explicit card, retry button.
  enrollmentCheckFailed: 'تعذّر التحقق من انتسابك لهذه السلسلة',
  // Ticket 22: the join form now collects the optional contact details the
  // API already accepts (phone + note), beside the name-when-none rule.
  joinPhoneLabel: 'الهاتف (اختياري)',
  joinPhonePlaceholder: 'مثال: 0551234567',
  joinNoteLabel: 'ملاحظة للشيخ (اختياري)',
  joinNotePlaceholder: 'اكتب ما يلزمني معرفته — أي اجتماع متوقع أو سؤال',
  joinToastSuccess: 'تم إرسال طلب الانضمام — بانتظار المراجعة',
  // Ticket 01: the real key vault replaces the old stub.
  vaultCardHint: 'مفاتيح النماذج تُخزّن مشفّرة في قاعدة البيانات — لا تظهر في الملفات أو الواجهة.',
  vaultKeysTitle: 'مفاتيح المزوّدين',
  vaultAddKey: 'إضافة مفتاح',
  vaultRotate: 'تدوير المفتاح',
  vaultTest: 'اختبار المفتاح',
  vaultUsageTitle: 'سجل استخدام الذكاء الاصطناعي',
  vaultProvider: 'المزوّد',
  vaultKey: 'المفتاح',
  vaultWeight: 'الوزن (لكسر التعادل)',
  vaultQuota: 'الحد اليومي (فارغ = بلا حد)',
  vaultActive: 'مفعّل',
  vaultDisabled: 'معطّل',
  vaultLastUsed: 'آخر استخدام',
  vaultCooldown: 'فترة تهدئة',
  vaultNoKeys: 'لا توجد مفاتيح مضافة بعد.',
  vaultNoUsage: 'لا توجد مكالمات مسجّلة بعد.',
  vaultAddTitle: 'إضافة مفتاح مزوّد',
  vaultRotateTitle: 'تدوير مفتاح',
  vaultTestDone: 'نجح الاختبار',
  vaultTestFailed: 'فشل الاختبار',
  vaultDeleteConfirm: 'سيُحذف المفتاح نهائيًا — هل أنت متأكد؟',
  vaultKeyAdded: 'أُضيف المفتاح',
  vaultKeyRotated: 'دُوّر المفتاح',
  vaultKeyDeleted: 'حُذف المفتاح',
  vaultKeyToggled: 'تغيّرت حالة المفتاح',
  vaultTokens: 'الرموز',
  vaultLatency: 'الزمن',
  vaultDelete: 'حذف',
  vaultLoadMore: 'تحميل المزيد',
  vaultSkipReason: 'تم تجاوزه',
  // Ticket 02: transcription is a second status axis beside media readiness.
  captionsLabel: 'النصوص المصاحبة للتسجيل',
  transcriptionPending: 'التفريغ بانتظار التسجيل',
  transcriptionProcessing: 'جارٍ تفريغ التسجيل…',
  transcriptionReady: 'التفريغ جاهز',
  transcriptionFailed: 'تعذّر التفريغ',
  retryTranscription: 'إعادة التفريغ',
  captionEditorTitle: 'تفريغ الدرس (قابل للتحرير)',
  captionEditorHint: 'عدّل النص وتوقيع كل مقطع — سيرى الطلاب التغيير فورًا.',
  captionAdd: 'إضافة مقطع',
  captionRemove: 'حذف المقطع',
  captionStart: 'البداية (ثانية)',
  captionEnd: 'النهاية (ثانية)',
  captionSave: 'حفظ التفريغ',
  captionsSaved: 'حُفظ التفريغ',
  // Ticket 03: Book passages review + RAG quality gate.
  bookPassagesTitle: 'مقاطع الكتاب وربطها بالشرح',
  bookPassagesHint: 'قسّم الذكاء الاصطناعي نص الكتاب واقترح مواضع الشرح — راجع الروابط قبل الحفظ؛ لا تُستخدم في الإجابات قبل مراجعتك.',
  bookPassagesGenerate: 'تقسيم نص الكتاب',
  bookPassagesRegenerate: 'إعادة التقسيم',
  bookPassageProcessing: 'جارٍ تقسيم نص الكتاب وربطه…',
  bookPassageReady: 'التقسيم جاهز',
  bookPassageFailed: 'تعذّر تقسيم نص الكتاب',
  bookPassagesEmpty: 'لا توجد مقاطع بعد — قسّم نص الكتاب أولًا.',
  bookPassagePages: 'الصفحات',
  bookPassageLinked: 'مواضع الشرح',
  bookPassageNoLinks: 'لا يوجد ربط بعد',
  bookPassageAddLink: 'ربط بمقطع تفريغ',
  bookPassageSaveReview: 'حفظ المراجعة',
  bookPassagesSaved: 'حُفظت المراجعة وبدأت إعادة الفهرسة',
  bookPassagesStale: 'النص تغيّر — أعد التقسيم والمراجعة قبل أن تُستخدم المقاطع في الإجابات.',
  indexPending: 'الفهرسة بانتظار اكتمال المحتوى',
  indexProcessing: 'جارٍ فهرسة محتوى الدرس…',
  indexReady: 'الفهرسة جاهزة',
  indexFailed: 'تعذّرت الفهرسة',
  reindexCourse: 'إعادة فهرسة السلسلة',
  reindexQueued: 'بدأت إعادة الفهرسة',
  ragGateTitle: 'بوابة جودة المحادثة الذكية',
  ragGateHint: 'شغّل سكريبت التقييم أولًا ثم قيّم كل إجابة — تُفتح المحادثة عند نجاح التقييم.',
  ragGatePassed: 'ناجح — المحادثة مفتوحة',
  ragGateFailed: 'راسب — المحادثة مغلقة',
  ragGatePending: 'بانتظار التقييم',
  ragGateNoRun: 'لا يوجد تشغيل تقييم بعد.',
  ragGateSave: 'حفظ الدرجات',
  ragGateSaved: 'حُفظت درجات التقييم',
  ragRefused: 'غير مشروح في الدروس',
  ragGradePass: 'ناجح',
  ragGradeFail: 'راسب',
  ragCourse: 'السلسلة',
  ragSelectCourse: 'اختر سلسلة',
  // Ticket 04: a stored pass under another pipeline version is stale.
  ragGateStale: 'اجتاز بنسخة قديمة — أعد التشغيل والتقييم',
  // Ticket 04: per-course chat surface.
  chatTitle: 'المحادثة الذكية',
  chatHint: 'اسأل من الدروس فقط — كل إجابة بمرجع الدرس والوقت.',
  chatPlaceholder: 'اكتب سؤالك من محتوى الدروس…',
  chatAsk: 'اسأل',
  askLessons: 'اسأل الدروس',
  chatThinking: 'جارٍ التفكير…',
  chatRefused: 'هذا غير مشروح في الدروس',
  // Gate/quota copy comes from details.json via localizeDetail (single
  // source); only the never-joined prompt lives here.
  chatJoinPrompt: 'لم تنضم بعد — استخدم صندوق الانضمام في لوحتك.',
  chatJoinCta: 'إلى لوحتك للانضمام',
  chatSourceVoice: 'من التسجيل',
  chatSourceBook: 'من الكتاب',
  chatRemainingToday: (n: number): string => `المتبقي اليوم: ${n}`,
  chatYou: 'أنت',
  chatAnswer: 'الإجابة',
  // Ticket 04 Slice 4C: server-persisted conversation history.
  chatSessions: 'محادثاتي',
  chatNew: 'محادثة جديدة',
  chatNoSessions: 'لا توجد محادثات بعد — أول سؤال لك يبدأ واحدة.',
  chatDeleteTitle: 'حذف المحادثة',
  chatDeleteMessage: (title: string): string =>
    `ستُحذف «${title}» نهائيًا مع كل رسائلها.`,
  chatDeleteConfirm: 'احذف المحادثة',
  chatDeleteShort: 'حذف',
  chatDeleteSessionLabel: (title: string): string => `حذف: ${title}`,
  // Ticket 05: AI exam generation draft → review → publish.
  examDraft: 'مسودة',
  examPublished: 'منشور',
  examGenerate: 'توليد اختبار',
  examGenerateTitle: 'توليد اختبار جديد',
  examGenerateHint: 'يُنشئ مسودة للمراجعة من محتوى دروسك فقط — لا يظهر للطلاب قبل النشر.',
  examGenerateSubmit: 'ابدأ التوليد',
  examGenerating: 'جارٍ توليد الاختبار…',
  examGenerateDone: 'جاهز — افتح المسودة للمراجعة',
  examGenerateRegenerate: 'توليد مسودة جديدة',
  examManualDraftHint: 'يُنشأ الاختبار كمسودة — أضف الأسئلة ثم انشره عندما يجهز.',
  examPublish: 'نشر الاختبار',
  examPublishConfirmTitle: 'نشر الاختبار',
  examPublishConfirmBody: 'سيصبح الاختبار ظاهرًا للطلاب المفعّلين وفق إعدادات النشر. هل تريد النشر؟',
  examPublishConfirmLabel: 'نشر',
  examPublishedToast: 'نُشر الاختبار',
  examPublishFailed: 'تعذّر نشر الاختبار',
  examGenerateFailedFallback: 'تعذّر توليد الاختبار — أعد المحاولة',
  examGenerationNoContent: 'لا يوجد محتوى في الدروس المختارة — أضف نص الكتاب أو التفريغ أولًا',
  examScope: 'النطاق',
  examScopeLesson: 'درس واحد',
  examScopeLessons: 'عدة دروس',
  examScopeCourse: 'السلسلة كاملة',
  examSelectLesson: 'اختر درسًا',
  examSelectLessons: 'اختر الدروس',
  examNoLessons: 'لا توجد دروس في هذه السلسلة بعد',
  examQuestionTypes: 'أنواع الأسئلة والأعداد والدرجات',
  examTypeMcq: 'اختيار من متعدد',
  examTypeTf: 'صح / خطأ',
  examTypeEssay: 'مقالية',
  examCountLabel: 'العدد',
  examScoreLabel: 'درجة السؤال',
  examDifficulty: 'الصعوبة',
  examDifficultyEasy: 'سهل',
  examDifficultyMedium: 'متوسط',
  examDifficultyHard: 'صعب',
  examLanguage: 'اللغة',
  examLanguageArabic: 'العربية',
  examLanguageEnglish: 'الإنجليزية',
  examExampleQuestions: 'أسئلة مثال (اختياري)',
  examExamplePlaceholder: 'اكتب مثالًا أو أكثر لأسلوب الأسئلة المطلوبة…',
  examTitleOptional: 'عنوان الاختبار (اختياري)',
  examGenerationNeedsSpec: 'اختر نوعًا واحدًا على الأقل بعدد أكبر من صفر',
  examGenerationInvalidCount: 'العدد يجب أن يكون صحيحًا من 0 إلى 50',
  examGenerationInvalidScore: 'درجة السؤال يجب أن تكون أكبر من صفر',
  examGenerationNeedsLesson: 'اختر درسًا واحدًا على الأقل',
  examGeneratingRetry: 'تعذّر بدء التوليد — أعد المحاولة',
  // Hallmark ticket 02 (landing + join dialog): the approved preview copy,
  // one owner for all of it.
  landingEyebrow: 'منصة عربية لحلقات العلم',
  landingTitle: 'حلقتك العلمية بين الشيخ وطلابه، منظمة في مكان واحد',
  landingLede:
    'مجلس يربط الشيخ بطلابه في حلقة خاصة: ترفع فيها الدروس الصوتية والنصوص والمرفقات، وتضع الاختبارات، وتتابع الأسئلة والدرجات. الطالب ينضم برمز الحلقة وبموافقة الشيخ، فلا يختلط طلاب حلقتك بغيرهم.',
  landingCreateCircle: 'أنشئ حلقتك كشيخ',
  landingHowItWorks: 'كيف يعمل مجلس؟',
  landingPillCircle: 'حلقة خاصة برمز الحلقة',
  landingPillApproval: 'انضمام بموافقة الشيخ',
  landingPillContent: 'دروس ومرفقات واختبارات',
  landingPlateCaption: 'مجلس: حلقة العلم كما ينبغي أن تُدار',
  landingFeaturesEyebrow: 'ماذا يقدم مجلس؟',
  landingFeaturesTitle: 'كل ما تحتاجه الحلقة في مساحة واحدة مرتبطة',
  landingFeaturesLede:
    'بدل أن تتفرق التسجيلات والمرفقات والأسئلة بين مجموعات محادثة متعددة، يجمع مجلس الدرس بمرفقاته واختباره وأسئلة الطلاب في حلقة واحدة خاصة.',
  landingFeature1Title: 'حلقة خاصة لكل شيخ',
  landingFeature1Body:
    'ينشئ الشيخ حلقته ويشارك رمزها مع طلابه. يرسل الطالب طلب الانضمام، ولا يدخل الحلقة إلا بعد موافقة الشيخ.',
  landingFeature2Title: 'دروس صوتية ونصوص ومرفقات',
  landingFeature2Body:
    'كل درس له تسجيل صوتي، وتفريغ نصي عند تجهيزه، ومرفقات مثل ملفات PDF والصور وصفحات الكتاب المقرر.',
  landingFeature3Title: 'اختبارات وتصحيح وسجل درجات',
  landingFeature3Body:
    'يضع الشيخ اختبارات بعد الدروس: الأسئلة الاختيارية تصحح تلقائياً، والمقالية يراجعها الشيخ، مع سجل درجات واضح.',
  landingFeature4Title: 'سؤال وجواب داخل الحلقة',
  landingFeature4Body:
    'يسأل الطالب عن أي درس من داخل الحلقة، والإجابة ترجع إلى الدرس والصفحات والتوقيت الذي ورد فيه الكلام.',
  landingHowEyebrow: 'كيف يعمل؟',
  landingHowTitle: 'ثلاث خطوات من إنشاء الحلقة إلى مذاكرة الدرس',
  landingStep1Title: 'الشيخ ينشئ الحلقة',
  landingStep1Body: 'يُنشئ الشيخ حسابه، ثم ينشئ حلقة باسمها ووصفها والكتاب المقرر إن كان هناك كتاب.',
  landingStep2Title: 'الطلاب يطلبون الانضمام',
  landingStep2Body:
    'يشارك الشيخ رمز الحلقة مع طلابه. يسجّل الطالب حسابه ويرسل الرمز، ثم ينتظر موافقة الشيخ على الطلب.',
  landingStep3Title: 'الدروس والمتابعة',
  landingStep3Body: 'يرفع الشيخ الدروس والمرفقات والاختبارات، ويستمع الطالب ويذاكر ويختبر نفسه ويراجع درجاته.',
  landingAudienceEyebrow: 'لمن هذا الموقع؟',
  landingAudienceTitle: 'للشيخ الذي يريد تنظّم حلقتك، وللطالب الذي يريد المذاكرة بجدية',
  landingForSheikh: 'للشيخ',
  landingForSheikhLede: 'أدوات هادئة لإدارة حلقتك العلمية دون تشتت.',
  landingSheikhItem1: 'إنشاء حلقة خاصة وإدارة طلبات الانضمام.',
  landingSheikhItem2: 'رفع الدروس الصوتية والمرفقات والكتاب المقرر.',
  landingSheikhItem3: 'إنشاء اختبارات ومراجعة المقالية ومتابعة الدرجات.',
  landingSheikhItem4: 'الاطلاع على أسئلة الطلاب عن الدروس.',
  landingForStudent: 'للطالب',
  landingForStudentLede: 'كل دروس حلقتك في مكان واحد، من أول الاستماع إلى المراجعة.',
  landingStudentItem1: 'الانضمام إلى حلقة شيخك برمز الحلقة.',
  landingStudentItem2: 'سماع الدروس ومتابعة التفريغ النصي.',
  landingStudentItem3: 'فتح المرفقات وحل الاختبارات.',
  landingStudentItem4: 'مراجعة محاولاتك ودرجاتك وسؤال الشيخ عن الدرس.',
  landingCtaTitle: 'ابدأ حلقتك على مجلس',
  landingCtaBody:
    'أنشئ حساب الشيخ وابدأ برفع أول درس، أو اطلب من طلابك إنشاء حساباتهم والانضمام برمز الحلقة.',
  landingCtaSignup: 'إنشاء حساب جديد',
  landingCtaLogin: 'لدي حساب، تسجيل الدخول',
  joinDialogLede:
    'أدخل رمز الحلقة الذي شاركه معك شيخك. يُرسل طلبك إلى الشيخ، ولا تظهر دروس الحلقة إلا بعد موافقته.',
  joinCodeHint: 'تجد الرمز عند الشيخ أو في رسالة الدعوة.',
  joinDialogTitle: 'الانضمام إلى حلقة برمزها',
  joinSubmit: 'إرسال طلب الانضمام',
  joinSent: 'تم إرسال طلبك إلى الشيخ. ستصلك النتيجة بعد مراجعة الطلب.',
  joinDone: 'تم',
  landingQuickNote: 'نبذة سريعة',
  majlisLogoAlt: 'شعار مجلس',
  bookPrefix: 'الكتاب:',
  pagesWord: 'صفحات',
  myAttemptsLede: (title: string): string => `سجل محاولاتك ودرجاتك في اختبار ${title}.`,
  listen: 'استمع',
} as const

// Ticket 01: outcomes are a native DB enum; one Arabic label here keeps the
// vault list and the usage log in agreement without a second hand-kept copy.
export const llmOutcomeAr: Record<string, string> = {
  success: 'نجح',
  rate_limited: 'تجاوز المزوّد الحد',
  provider_error: 'خطأ في المزوّد',
  client_error: 'المفتاح أو الطراز مرفوض',
  network_error: 'تعذّر الاتصال بالمزوّد',
  skipped_cooldown: 'مُتجاوز — فترة تهدئة',
  skipped_quota: 'مُتجاوز — استُنفد الحد اليومي',
}

// --- Error copy -------------------------------------------------------------
//
// The backend answers in English (AGENTS.md) and the UI shows Arabic. The
// mapping lives in details.json: one entry per detail the backend can send,
// carrying the Arabic the user reads. `ar: null` means the English passes
// through on purpose, with a note saying why.
//
// details.json is the contract between the two packages:
// backend/tests/test_error_details_contract.py fails when a service raises a
// detail that has no entry here, so a new error can never ship untranslated.

export type CatalogEntry = {
  id: string
  detail?: string
  pattern?: string
  sample?: string
  ar: string | null
  note?: string
  framework?: boolean
}

const catalog = details.entries as CatalogEntry[]

const matchers = catalog.map((entry) => ({
  entry,
  matches: entry.detail
    ? (detail: string) => detail === entry.detail
    : (detail: string) => new RegExp(entry.pattern as string).test(detail),
}))

/**
 * The Arabic for a catalog entry, addressed by its stable id.
 *
 * The id is the contract: the English detail belongs to the backend and may
 * be reworded, but an id never changes, so a caller that needs a specific
 * message (a client-side guard, a seam with its own context) reaches it
 * without re-typing the backend's English.
 */
export function detailById(id: string): string {
  return catalog.find((entry) => entry.id === id)?.ar ?? str.unexpectedError
}

/** The 429 message — one copy, shared by the toast and the inline error. */
export const rateLimitedMessage = detailById('rate_limited')

// Ticket 02: a failed job stores a machine code (native PG enum) in the
// lesson payload. The Arabic lives with the other backend-copy in details.json
// so the contract test covers a new code the moment it is added.
const transcriptionMessages = details.transcription_errors as Record<string, string>

export function transcriptionErrorAr(code: string | null | undefined): string {
  return (code && transcriptionMessages[code]) || str.transcriptionFailed
}

// Ticket 03: knowledge-pipeline failure codes (native PG enum on the lesson
// payload, writers only) — one Arabic wording each, next to transcription's.
export const knowledgeErrorAr: Record<string, string> = {
  mapping_failed: 'تعذّر تقسيم نص الكتاب — أعد المحاولة',
  mapping_quota_exceeded: 'حصة الذكاء الاصطناعي مستنفدة — أعد المحاولة لاحقًا',
  indexing_failed: 'تعذّرت فهرسة الدرس — أعد الفهرسة',
  indexing_quota_exceeded: 'حصة الذكاء الاصطناعي مستنفدة — أعد الفهرسة لاحقًا',
}

export function knowledgeErrorText(code: string | null | undefined): string {
  return (code && knowledgeErrorAr[code]) || str.unexpectedError
}

// Ticket 05: generation job error codes (native PG enum); the quota code uses
// the shared busy copy from the error catalog so the user sees one wording.
export function generationErrorAr(code: string | null | undefined): string {
  if (code === 'generation_quota_exceeded') {
    return detailById('llm_all_keys_unavailable')
  }
  if (code === 'generation_no_content') return str.examGenerationNoContent
  if (code === 'generation_failed') return str.examGenerateFailedFallback
  return str.examGenerateFailedFallback
}

export function indexStatusAr(status: string | undefined): string {
  if (status === 'processing') return str.indexProcessing
  if (status === 'ready') return str.indexReady
  if (status === 'failed') return str.indexFailed
  return str.indexPending
}

export function passageStatusAr(status: string | undefined): string {
  if (status === 'processing') return str.bookPassageProcessing
  if (status === 'ready') return str.bookPassageReady
  if (status === 'failed') return str.bookPassageFailed
  return str.bookPassagesEmpty
}

// One wording per transcription state, shared by the student page and the
// writer panel so the same status can never show two labels.
export function transcriptionStatusAr(status: string | undefined): string {
  if (status === 'processing') return str.transcriptionProcessing
  if (status === 'ready') return str.transcriptionReady
  if (status === 'failed') return str.transcriptionFailed
  return str.transcriptionPending
}

// Ticket 23: one Arabic label per invite status, shared by the admin list and
// the acceptance page so the same invite can never show two wordings. The
// three terminal states address the details.json catalog directly, so labels
// and the error toasts for the same states agree word for word by
// construction instead of by two hand-kept copies.
export const inviteStatusAr: Record<InviteStatus, string> = {
  active: 'بانتظار القبول',
  used: detailById('invite_used'),
  revoked: detailById('invite_revoked'),
  expired: detailById('invite_expired'),
}

function localizeOne(detail: string): string {
  for (const { entry, matches } of matchers) {
    if (matches(detail)) return entry.ar ?? detail
  }
  return str.unexpectedError
}

/**
 * The Arabic message for a backend error detail.
 *
 * A 422 carries one validation message per field; the transport joins them
 * with newlines and each is translated on its own.
 */
export function localizeDetail(detail: string): string {
  const lines = detail.split('\n')
  if (lines.length > 1) return lines.map(localizeOne).join('، ')
  return localizeOne(detail)
}

// The exam seams answer in English and the SERVER knows who the caller is,
// so the message is picked from the detail instead of re-deriving the writer
// rule in the browser. A writer (ADR-0007) is told to use the preview; anyone
// else is told they are not enrolled.
export function localizeExamError(detail: string): string {
  if (/not authorized/i.test(detail)) return detailById('exam_not_enrolled')
  return localizeDetail(detail)
}
