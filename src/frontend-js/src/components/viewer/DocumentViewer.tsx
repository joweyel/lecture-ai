import { lazy, Suspense, useEffect, useRef, useState } from "react"
import type { Source } from "../../api/types"
import { citePosition } from "../../lib/cite"
import { MarkdownView } from "./MarkdownView"
import { Spinner } from "../ui/Primitives"

// pdf.js and its worker are well over a megabyte and are only needed once
// somebody opens a PDF citation, so they load on demand rather than at start
const PdfView = lazy(() =>
  import("./PdfView").then((module) => ({ default: module.PdfView })),
)

interface Offset {
  x: number
  y: number
}

/**
 * The panel a citation opens.
 *
 * Which view it shows follows the source's `locator`: a markdown chunk
 * carries line numbers and has no pages to turn, a PDF chunk carries pages.
 *
 * The panel can be dragged by its header and resized from its corner, so a
 * slide can be put beside the answer it supports rather than on top of it.
 */
export function DocumentViewer({
  source,
  onClose,
}: {
  source: Source
  onClose: () => void
}) {
  // Escape closes, which is what a reader expects of an overlay
  useEffect(() => {
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") onClose()
    }
    window.addEventListener("keydown", onKey)
    return () => window.removeEventListener("keydown", onKey)
  }, [onClose])

  // Measured from where the panel would sit on its own, so it opens centred
  // and only moves once dragged
  const [offset, setOffset] = useState<Offset>({ x: 0, y: 0 })
  const [dragging, setDragging] = useState(false)
  const from = useRef({ pointerX: 0, pointerY: 0, x: 0, y: 0 })

  function onPointerDown(event: React.PointerEvent) {
    // The close button lives in the header too, and must stay clickable
    if ((event.target as HTMLElement).closest("button")) return
    event.currentTarget.setPointerCapture(event.pointerId)
    from.current = {
      pointerX: event.clientX,
      pointerY: event.clientY,
      x: offset.x,
      y: offset.y,
    }
    setDragging(true)
  }

  function onPointerMove(event: React.PointerEvent) {
    if (!dragging) return
    setOffset({
      x: from.current.x + (event.clientX - from.current.pointerX),
      y: from.current.y + (event.clientY - from.current.pointerY),
    })
  }

  function endDrag(event: React.PointerEvent) {
    if (!dragging) return
    event.currentTarget.releasePointerCapture(event.pointerId)
    setDragging(false)
  }

  const byLine = source.locator === "line"

  return (
    // `pointer-events-none` on the backdrop, restored on the panel: a dragged
    // panel should not be trapped by the overlay it sits on
    <div className="pointer-events-none fixed inset-0 z-50 flex items-center justify-center p-4">
      <div
        style={{ transform: `translate(${offset.x}px, ${offset.y}px)` }}
        className="pointer-events-auto flex max-h-full w-full max-w-4xl resize flex-col overflow-hidden rounded-2xl border border-[var(--color-border-subtle)] bg-[var(--color-surface-raised)] shadow-2xl"
        role="dialog"
        aria-label={source.document_title}
      >
        <header
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={endDrag}
          onPointerCancel={endDrag}
          onDoubleClick={() => setOffset({ x: 0, y: 0 })}
          title="Drag to move, double-click to recentre"
          className={`flex shrink-0 items-start gap-3 border-b border-[var(--color-border-subtle)] px-4 py-3 select-none ${
            dragging ? "cursor-grabbing" : "cursor-grab"
          }`}
        >
          <div className="min-w-0">
            <h2 className="truncate text-sm font-semibold">{source.document_title}</h2>
            <p className="text-xs text-[var(--color-ink-muted)]">
              {citePosition(source.pages, source.locator)}
            </p>
          </div>
          <button
            onClick={onClose}
            className="ml-auto rounded-lg px-2.5 py-1 text-sm hover:bg-[var(--color-accent-soft)]"
          >
            Close
          </button>
        </header>

        <div className="min-h-0 flex-1 overflow-auto p-4">
          {/* Keyed by the chunk, so opening a second citation builds a fresh
              view instead of reusing the open one. Without this the page
              number, the zoom and the "whole document" toggle carry over from
              the previous citation, and a page number can land past the end
              of the document that follows it */}
          {byLine ? (
            <MarkdownView
              key={source.chunk_id}
              documentId={source.document_id}
              firstLine={source.pages[0] ?? 1}
              lastLine={source.pages[source.pages.length - 1] ?? 1}
            />
          ) : (
            <Suspense fallback={<Spinner label="Loading the viewer" />}>
              <PdfView
                key={source.chunk_id}
                documentId={source.document_id}
                pages={source.pages}
              />
            </Suspense>
          )}
        </div>
      </div>
    </div>
  )
}
