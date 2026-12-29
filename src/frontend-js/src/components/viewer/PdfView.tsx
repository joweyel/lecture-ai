import { useEffect, useMemo, useRef, useState } from "react"
import { Document, Page, pdfjs } from "react-pdf"
import workerUrl from "pdfjs-dist/build/pdf.worker.min.mjs?url"
import "react-pdf/dist/Page/AnnotationLayer.css"
import "react-pdf/dist/Page/TextLayer.css"
import { api } from "../../api/client"
import { Button, Spinner } from "../ui/Primitives"

// `?url` makes Vite emit the worker as an asset and hand back its real URL.
// `new URL(specifier, import.meta.url)` cannot do this for a package name:
// it only resolves relative paths, so the worker 404s and every PDF fails
// with "Failed to fetch". Bundling it also keeps pdf.js off a CDN, which
// would not work offline
pdfjs.GlobalWorkerOptions.workerSrc = workerUrl

/** Page width at 100%, before the zoom factor is applied. */
const BASE_WIDTH = 760
const MIN_ZOOM = 0.5
const MAX_ZOOM = 4

function clampZoom(value: number): number {
  return Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, value))
}

/** A PDF opened at the cited page, with the neighbouring pages reachable. */
export function PdfView({
  documentId,
  pages,
}: {
  documentId: string
  pages: number[]
}) {
  const cited = pages[0] ?? 1
  const [page, setPage] = useState(cited)
  const [total, setTotal] = useState<number | null>(null)
  const [error, setError] = useState<unknown>(null)
  const [zoom, setZoom] = useState(1)
  const [dragging, setDragging] = useState(false)

  const [bytes, setBytes] = useState<Uint8Array | null>(null)

  // Fetched here rather than left to react-pdf, which asks for the file in
  // byte ranges. A ranged request is preflighted and its failures surface as
  // a bare "Failed to fetch", with the real cause only in the browser's
  // console. One plain request avoids the preflight and reports what broke
  useEffect(() => {
    const abort = new AbortController()
    setBytes(null)
    setError(null)
    fetch(api.fileUrl(documentId), { signal: abort.signal })
      .then(async (response) => {
        if (!response.ok) {
          throw new Error(`The backend answered ${response.status} for this file`)
        }
        setBytes(new Uint8Array(await response.arrayBuffer()))
      })
      .catch((reason: unknown) => {
        if (abort.signal.aborted) return
        const detail = reason instanceof Error ? reason.message : String(reason)
        setError(
          new Error(
            `Could not load the file from ${api.fileUrl(documentId)}: ${detail}`,
          ),
        )
      })
    return () => abort.abort()
  }, [documentId])

  // react-pdf reloads whenever this prop changes identity, so the wrapper
  // around the bytes has to be built once per document rather than per render
  const source = useMemo(() => (bytes ? { data: bytes } : null), [bytes])

  const viewport = useRef<HTMLDivElement>(null)
  // Where the pointer was and how far the box was scrolled when the drag
  // began. Kept in a ref because a drag updates faster than React re-renders
  const dragFrom = useRef({ x: 0, y: 0, left: 0, top: 0 })

  // Ctrl or Cmd with the wheel zooms, which is what every document viewer
  // does. A plain wheel keeps scrolling the page.
  //
  // Attached by hand rather than through `onWheel`, because React registers
  // wheel listeners as passive, where `preventDefault` is ignored. Without it
  // the browser zooms the whole page on top of the PDF
  useEffect(() => {
    const box = viewport.current
    if (!box) return
    function onWheel(event: WheelEvent) {
      if (!event.ctrlKey && !event.metaKey) return
      event.preventDefault()
      setZoom((value) => clampZoom(value - event.deltaY * 0.002))
    }
    box.addEventListener("wheel", onWheel, { passive: false })
    return () => box.removeEventListener("wheel", onWheel)
  }, [])

  function onPointerDown(event: React.PointerEvent) {
    const box = viewport.current
    if (!box) return
    // Let a text selection start on the text layer instead of panning
    if ((event.target as HTMLElement).closest(".react-pdf__Page__textContent")) return
    event.currentTarget.setPointerCapture(event.pointerId)
    dragFrom.current = {
      x: event.clientX,
      y: event.clientY,
      left: box.scrollLeft,
      top: box.scrollTop,
    }
    setDragging(true)
  }

  function onPointerMove(event: React.PointerEvent) {
    if (!dragging) return
    const box = viewport.current
    if (!box) return
    box.scrollLeft = dragFrom.current.left - (event.clientX - dragFrom.current.x)
    box.scrollTop = dragFrom.current.top - (event.clientY - dragFrom.current.y)
  }

  function endDrag(event: React.PointerEvent) {
    if (!dragging) return
    event.currentTarget.releasePointerCapture(event.pointerId)
    setDragging(false)
  }

  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-2">
        <Button
          onClick={() => setPage((value) => Math.max(1, value - 1))}
          disabled={page <= 1}
        >
          Previous
        </Button>
        <span className="text-xs text-[var(--color-ink-muted)]">
          Page {page}
          {total !== null && ` of ${total}`}
          {page !== cited && (
            <button
              onClick={() => setPage(cited)}
              className="ml-2 text-[var(--color-accent)] underline"
            >
              back to the citation
            </button>
          )}
        </span>
        <Button
          onClick={() => setPage((value) => (total ? Math.min(total, value + 1) : value + 1))}
          disabled={total !== null && page >= total}
        >
          Next
        </Button>

        <span className="mx-1 h-5 w-px bg-[var(--color-border-subtle)]" />

        <Button onClick={() => setZoom((v) => clampZoom(v - 0.25))} disabled={zoom <= MIN_ZOOM}>
          &minus;
        </Button>
        <button
          onClick={() => setZoom(1)}
          title="Back to 100%"
          className="min-w-12 text-center font-mono text-xs text-[var(--color-ink-muted)] hover:text-[var(--color-accent)]"
        >
          {Math.round(zoom * 100)}%
        </button>
        <Button onClick={() => setZoom((v) => clampZoom(v + 0.25))} disabled={zoom >= MAX_ZOOM}>
          +
        </Button>

        <a
          href={api.fileUrl(documentId)}
          target="_blank"
          rel="noreferrer"
          className="ml-auto text-xs text-[var(--color-accent)] underline"
        >
          Open the file
        </a>
      </div>

      {error != null && (
        <div className="space-y-2">
          {/* The bytes could not be fetched, but an embedded view is a
              navigation rather than a sub-resource request, which a blocking
              browser extension usually lets through. `#page=` is understood
              by every built-in PDF viewer, so it still opens at the citation */}
          <iframe
            src={`${api.fileUrl(documentId)}#page=${page}`}
            title={`Document at page ${page}`}
            className="h-[70vh] w-full rounded-lg border border-[var(--color-border-subtle)]"
          />
          <details className="text-[11px] text-[var(--color-ink-muted)]">
            <summary className="cursor-pointer">
              Shown in the browser's own viewer. Zoom and panning are not
              available here.
            </summary>
            <p className="mt-1 font-mono">
              {error instanceof Error ? error.message : String(error)}
            </p>
          </details>
        </div>
      )}

      <div
        hidden={error != null}
        ref={viewport}
        onPointerDown={onPointerDown}
        onPointerMove={onPointerMove}
        onPointerUp={endDrag}
        onPointerCancel={endDrag}
        className={`max-h-[70vh] overflow-auto rounded-lg border border-[var(--color-border-subtle)] bg-[var(--color-surface)] p-2 ${
          dragging ? "cursor-grabbing select-none" : "cursor-grab"
        }`}
      >
        <div className="flex min-h-full justify-center">
          <Document
            file={source}
            onLoadSuccess={({ numPages }) => setTotal(numPages)}
            onLoadError={setError}
            loading={<Spinner label="Loading the slide" />}
            error={<span className="text-sm">This document could not be rendered.</span>}
          >
            <Page
              pageNumber={page}
              width={BASE_WIDTH * zoom}
              renderAnnotationLayer={false}
              loading={<Spinner />}
            />
          </Document>
        </div>
      </div>

      <p className="text-[11px] text-[var(--color-ink-muted)]">
        Drag to pan, ctrl or cmd with the wheel to zoom.
      </p>
    </div>
  )
}
