/**
 * Rewrite LaTeX math delimiters into the ones `remark-math` renders.
 *
 * Models write `\(x\)` and `\[...\]`; `remark-math` only reads `$` and `$$`.
 * Ported from `as_streamlit_latex` in `mentor.py`, which exists for the same
 * reason against Streamlit.
 *
 * Code is left alone, so an answer explaining that inline maths is written
 * as `\(x\)` keeps the delimiters it is talking about.
 */

// Fenced blocks and inline spans, captured so `split` keeps them
const CODE = /(```[\s\S]*?```|`[^`\n]*`)/

export function asMathDelimiters(answer: string): string {
  const parts = answer.split(CODE)
  return parts
    .map((part, position) => {
      if (position % 2) return part // A captured code span
      return part
        .replace(/\\\[([\s\S]+?)\\\]/g, "$$$$$1$$$$")
        .replace(/\\\(([\s\S]+?)\\\)/g, "$$$1$$")
    })
    .join("")
}
