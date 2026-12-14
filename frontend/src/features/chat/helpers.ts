import type { CitationOut } from '../../api/types'

/** Citation timestamp as mm:ss (LTR), from the chunk's start offset. */
export function formatTimestampMs(startMs: number): string {
  const total = Math.max(0, Math.floor(startMs / 1000))
  const m = Math.floor(total / 60)
  const s = total % 60
  return `${String(m).padStart(2, '0')}:${String(s).padStart(2, '0')}`
}

/** Where a citation jumps: the server-built link, else the lesson page. */
export function citationHref(citation: CitationOut): string {
  return citation.link || `/lessons/${citation.lesson_id}`
}
