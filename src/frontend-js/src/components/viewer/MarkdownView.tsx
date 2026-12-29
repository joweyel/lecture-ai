import { useEffect, useState } from "react"
import Markdown from "react-markdown"
import remarkGfm from "remark-gfm"
import { fetchDocumentText } from "../../hooks/useDocuments"
import { lineWindow, type LineWindow } from "../../lib/markdown"
import { Button, ErrorNote, Spinner } from "../ui/Primitives"

/**
 * A markdown document opened at the cited lines.
 *
 * There is no page to jump to, so the view takes a window around the range
 * and renders it in three pieces: context, the citation, context. Each piece
 * is fence-repaired on its own, so a code block crossing a boundary becomes
 * two blocks rather than leaking its fence into the rest of the window.
 */
export function MarkdownView({
  documentId,
  firstLine,
  lastLine,
}: {
  documentId: string
  firstLine: number
  lastLine: number
}) {
  const [text, setText] = useState<string | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [whole, setWhole] = useState(false)

  useEffect(() => {
    let cancelled = false
    setText(null)
    setError(null)
    fetchDocumentText(documentId)
      .then((body) => !cancelled && setText(body))
      .catch((cause) => !cancelled && setError(cause))
    return () => {
      cancelled = true
    }
  }, [documentId])

  if (error) return <ErrorNote error={error} />
  if (text === null) return <Spinner label="Reading the document" />

  if (whole) {
    return (
      <div className="space-y-3">
        <Button onClick={() => setWhole(false)}>Back to the citation</Button>
        <div className="prose-answer text-sm">
          <Markdown remarkPlugins={[remarkGfm]}>{text}</Markdown>
        </div>
      </div>
    )
  }

  const window: LineWindow = lineWindow(text, firstLine, lastLine)

  return (
    <div className="space-y-2">
      <div className="flex items-center justify-between gap-3">
        <p className="text-xs text-[var(--color-ink-muted)]">
          Showing lines {window.from} to {window.to}
        </p>
        {!window.complete && (
          <Button onClick={() => setWhole(true)}>Show the whole document</Button>
        )}
      </div>

      {window.before && (
        <div className="prose-answer border-l-2 border-[var(--color-border-subtle)] pl-3 text-sm opacity-50">
          <Markdown remarkPlugins={[remarkGfm]}>{window.before}</Markdown>
        </div>
      )}

      <div className="prose-answer rounded-lg border-l-4 border-[var(--color-accent)] bg-[var(--color-accent-soft)] py-1 pl-3 text-sm">
        <Markdown remarkPlugins={[remarkGfm]}>{window.cited}</Markdown>
      </div>

      {window.after && (
        <div className="prose-answer border-l-2 border-[var(--color-border-subtle)] pl-3 text-sm opacity-50">
          <Markdown remarkPlugins={[remarkGfm]}>{window.after}</Markdown>
        </div>
      )}
    </div>
  )
}
