/**
 * Cutting a markdown file at a line range, without breaking its fences.
 *
 * A markdown chunk cites lines rather than pages, so the viewer shows a
 * window around them instead of a page. Slicing at an arbitrary line can
 * start or end inside a ``` block, which would make everything after it
 * render as code, so each piece is repaired independently.
 */

const FENCE = /^\s*```/

/** How many lines of context to show on each side of the cited span. */
export const CONTEXT_LINES = 20

/**
 * Close or reopen fences so a slice renders on its own.
 *
 * `openBefore` says whether the text that preceded this slice left a fence
 * open, in which case the slice has to reopen it to render as code.
 */
function repairFences(lines: string[], openBefore: boolean): string {
  const body = [...lines]
  if (openBefore) body.unshift("```")
  const fences = body.filter((line) => FENCE.test(line)).length
  if (fences % 2 === 1) body.push("```")
  return body.join("\n")
}

/** True when the lines before `index` leave a fence open. */
function insideFenceAt(lines: string[], index: number): boolean {
  let open = false
  for (let i = 0; i < index && i < lines.length; i++) {
    if (FENCE.test(lines[i] ?? "")) open = !open
  }
  return open
}

export interface LineWindow {
  /** Context above the citation, empty when the citation is near the top. */
  before: string
  /** The cited lines themselves. */
  cited: string
  /** Context below the citation. */
  after: string
  /** 1-based line numbers actually shown, for the header. */
  from: number
  to: number
  /** True when the window is the whole file. */
  complete: boolean
}

/**
 * Take a window around a 1-based, inclusive line range.
 *
 * The three pieces are repaired separately, so a code block crossing a
 * boundary becomes two blocks rather than leaking its fence into the rest.
 */
export function lineWindow(
  text: string,
  firstLine: number,
  lastLine: number,
  context: number = CONTEXT_LINES,
): LineWindow {
  const lines = text.split("\n")
  // 1-based and inclusive from the backend, clamped to the file
  const first = Math.max(1, Math.min(firstLine, lines.length))
  const last = Math.max(first, Math.min(lastLine, lines.length))

  const from = Math.max(1, first - context)
  const to = Math.min(lines.length, last + context)

  const beforeLines = lines.slice(from - 1, first - 1)
  const citedLines = lines.slice(first - 1, last)
  const afterLines = lines.slice(last, to)

  return {
    before: repairFences(beforeLines, insideFenceAt(lines, from - 1)),
    cited: repairFences(citedLines, insideFenceAt(lines, first - 1)),
    after: repairFences(afterLines, insideFenceAt(lines, last)),
    from,
    to,
    complete: from === 1 && to === lines.length,
  }
}
