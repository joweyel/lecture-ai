import Markdown from "react-markdown"
import remarkGfm from "remark-gfm"
import remarkMath from "remark-math"
import rehypeKatex from "rehype-katex"
import { asMathDelimiters } from "../../lib/latex"
import { rehypeCitations } from "../../lib/citations"

/**
 * Model output, rendered.
 *
 * The delimiter rewrite runs first because models write `\(x\)` while
 * `remark-math` reads `$x$`. KaTeX throws on malformed input by default,
 * which would blank the whole answer, so it is set to render the broken
 * fragment in red instead.
 */
export function AnswerMarkdown({
  text,
  onCite,
}: {
  text: string
  /** Called with the 1-based source number when a `[S1]` is clicked. */
  onCite?: (number: number) => void
}) {
  return (
    <div
      className="prose-answer text-[0.95rem] leading-relaxed"
      // One listener for the whole answer rather than one per citation: the
      // buttons are built by a rehype plugin, which cannot hold a callback
      onClick={(event) => {
        const button = (event.target as HTMLElement).closest("[data-citation]")
        if (!button || !onCite) return
        onCite(Number(button.getAttribute("data-citation")))
      }}
    >
      <Markdown
        remarkPlugins={[remarkGfm, remarkMath]}
        rehypePlugins={[
          [rehypeKatex, { throwOnError: false, strict: false }],
          rehypeCitations,
        ]}
      >
        {asMathDelimiters(text)}
      </Markdown>
    </div>
  )
}

/** A retrieved chunk. Same renderer, smaller and without the maths rewrite,
 *  since chunk text is raw source rather than model output. */
export function ChunkMarkdown({ text }: { text: string }) {
  return (
    <div className="prose-answer text-[0.85rem] leading-relaxed text-[var(--color-ink-muted)]">
      <Markdown remarkPlugins={[remarkGfm]}>{text}</Markdown>
    </div>
  )
}
