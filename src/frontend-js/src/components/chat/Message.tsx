import type { Source } from "../../api/types"
import { AnswerMarkdown } from "./Markdown"
import { SourceCard } from "./SourceCard"

export interface Turn {
  question: string
  answer: string | null
  sources: Source[]
  /** 1-based indices into `sources`, as the model reported them. */
  citations: number[]
  error?: string
}

export function Message({
  turn,
  onOpenSource,
}: {
  turn: Turn
  onOpenSource: (source: Source) => void
}) {
  const cited = new Set(turn.citations)

  return (
    <article className="space-y-3">
      <div className="flex justify-end">
        <p className="max-w-[80%] rounded-2xl rounded-br-sm bg-[var(--color-accent)] px-3.5 py-2 text-[0.95rem] text-white">
          {turn.question}
        </p>
      </div>

      {turn.error ? (
        <p className="rounded-xl border border-red-300 bg-red-50 px-3.5 py-2.5 text-sm text-red-800 dark:border-red-900 dark:bg-red-950/50 dark:text-red-300">
          {turn.error}
        </p>
      ) : (
        turn.answer !== null && (
          <div className="rounded-2xl rounded-bl-sm border border-[var(--color-border-subtle)] bg-[var(--color-surface-raised)] px-4 py-3">
            <AnswerMarkdown
              text={turn.answer}
              onCite={(number) => {
                // The model can cite a number it was never given
                const source = turn.sources[number - 1]
                if (source) onOpenSource(source)
              }}
            />
          </div>
        )
      )}

      {turn.sources.length > 0 && (
        // Closed by default: ten sources under every answer buries the next
        // question. `details` keeps its own state, so each turn is separate
        <details className="group space-y-1.5">
          <summary className="inline-flex cursor-pointer list-none items-center gap-1.5 text-xs font-medium tracking-wide text-[var(--color-ink-muted)] uppercase hover:text-[var(--color-accent)]">
            <span className="transition-transform group-open:rotate-90">&rsaquo;</span>
            {turn.sources.length} source{turn.sources.length === 1 ? "" : "s"}
            {cited.size > 0 && `, ${cited.size} cited`}
          </summary>
          <div className="mt-1.5 space-y-1.5">
            {turn.sources.map((source, index) => (
              <SourceCard
                key={source.chunk_id}
                source={source}
                number={index + 1}
                cited={cited.has(index + 1)}
                onOpen={onOpenSource}
              />
            ))}
          </div>
        </details>
      )}
    </article>
  )
}
