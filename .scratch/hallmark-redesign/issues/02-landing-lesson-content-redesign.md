# 02: Apply the approved landing, lesson player, and content-surface redesign

**What to build:** Extend the approved redesign beyond the shell to the landing page, lesson experience, and content surfaces. Visitors get a clear Arabic explanation of Majlis as a private circle linking sheikhs and students — join by circle code and sheikh approval, audio lessons with transcripts and attachments, exams and grades, and lesson Q&A — with refined ornament and smooth scroll-linked motion that respects reduced-motion preferences. Students get the restored arch/cassette audio player on the lesson page with working playback controls and the older attachment-card treatment. List and stat surfaces use lightly tinted, mostly transparent cards with soft borders so the zellige background remains visible through them, and usability upgrades include a join-by-code dialog, working search and course tabs, and an exam-attempts link. All behaviour remains Arabic-first and responsive without overflow.

**Blocked by:** 01 — Apply the Andalusian design foundation, app shell, and auth surfaces

**Status:** ready-for-agent

- [ ] Landing page copy clearly presents the platform's purpose and flows in natural Arabic: private circles, joining by code with sheikh approval, lessons and attachments, exams and grades, and Q&A; ornamental framing stays restrained.
- [ ] Landing scroll motion includes smooth staggered reveals, subtle parallax on selected decorative elements, and a scroll-progress indicator, with all motion disabled or reduced appropriately under `prefers-reduced-motion`.
- [ ] Lesson page restores the arch/cassette audio player and attachment-card styling, with working play/pause state, progress, skip, playback speed, mute, and caption controls; existing lesson data and access rules remain unchanged.
- [ ] Row lists and stat summaries render as softly outlined cards with roughly 20% surface opacity so the background remains visible behind them, in both themes.
- [ ] Usability extras work end to end: join-by-code dialog with validation and feedback, working course/dashboard search with empty state, functioning lessons and exams tabs, and an exam-attempts link where relevant.
- [ ] Every affected page is verified at desktop, tablet, and phone widths with no horizontal overflow, clipping, broken images, or console errors; reduced-motion mode shows content without scroll-triggered hiding.
- [ ] Automated tests cover the landing copy/behaviour, lesson player interactions, search/tabs/dialog behaviour, and responsive rendering; the full existing frontend and backend test suites remain green.

