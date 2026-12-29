import type { Source } from "../api/types"

/**
 * Write a source's position the way its unit reads.
 *
 * Mirrors `cite_position` in the backend's `retrieval/rag.py` and in
 * `mentor.py`. The three services share no code, so the wording is
 * duplicated rather than imported. Keep them identical.
 *
 * Returns `p. 12, 13`, `lines 120-156`, or `p. ?` when nothing was recorded.
 */
export function citePosition(pages: number[], locator?: string): string {
  if (!pages || pages.length === 0) return "p. ?"
  if (locator === "line") {
    const first = pages[0]
    const last = pages[pages.length - 1]
    return first === last ? `line ${first}` : `lines ${first}-${last}`
  }
  return `p. ${pages.join(", ")}`
}

/** True when a source points at lines in a markdown file rather than pages. */
export function isLineLocated(source: Source): boolean {
  return source.locator === "line"
}
