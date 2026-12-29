import { useState } from "react"
import type { Source } from "../../api/types"
import { citePosition } from "../../lib/cite"
import { ChunkMarkdown } from "./Markdown"
import { Badge } from "../ui/Primitives"

/**
 * One numbered source under an answer.
 *
 * `cited` marks the ones the model said it used, which is the difference
 * between what was retrieved and what the answer actually rests on.
 */
export function SourceCard({
  source,
  number,
  cited,
  onOpen,
}: {
  source: Source
  number: number
  cited: boolean
  onOpen: (source: Source) => void
}) {
  const [open, setOpen] = useState(false)

  return (
    <div
      className={`rounded-xl border bg-[var(--color-surface-raised)] transition-colors ${
        cited
          ? "border-[var(--color-accent)]"
          : "border-[var(--color-border-subtle)]"
      }`}
    >
      <div className="flex items-start gap-2.5 p-2.5">
        <span
          className={`mt-0.5 shrink-0 rounded-md px-1.5 py-0.5 font-mono text-xs ${
            cited
              ? "bg-[var(--color-accent)] text-white"
              : "bg-[var(--color-accent-soft)] text-[var(--color-ink-muted)]"
          }`}
        >
          S{number}
        </span>

        <div className="min-w-0 flex-1">
          <p className="truncate text-sm font-medium" title={source.document_title}>
            {source.document_title}
          </p>
          <p className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-[var(--color-ink-muted)]">
            <span>{citePosition(source.pages, source.locator)}</span>
            {source.carried && <Badge>from an earlier turn</Badge>}
            {source.rerank_score != null && (
              <span className="font-mono">rerank {source.rerank_score.toFixed(3)}</span>
            )}
            {source.vector_rank != null && (
              <span className="font-mono">v{source.vector_rank}</span>
            )}
            {source.text_rank != null && (
              <span className="font-mono">t{source.text_rank}</span>
            )}
          </p>
        </div>

        <div className="flex shrink-0 gap-1">
          <button
            onClick={() => setOpen((value) => !value)}
            className="rounded-md px-2 py-1 text-xs text-[var(--color-ink-muted)] hover:bg-[var(--color-accent-soft)]"
          >
            {open ? "Hide text" : "Text"}
          </button>
          <button
            onClick={() => onOpen(source)}
            className="rounded-md px-2 py-1 text-xs font-medium text-[var(--color-accent)] hover:bg-[var(--color-accent-soft)]"
            title="Open the document at this position"
          >
            Open
          </button>
        </div>
      </div>

      {open && (
        <div className="border-t border-[var(--color-border-subtle)] px-2.5 py-2">
          <ChunkMarkdown text={source.content} />
        </div>
      )}
    </div>
  )
}
