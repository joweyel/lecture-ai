import { useEffect, useMemo, useRef, useState } from "react"
import type { Document } from "../../api/types"
import { Button, Input, Select } from "../ui/Primitives"

/** The filter entry for documents that belong to no lecture edition. */
const UNFILED = "In no lecture"

/** How many picked documents are listed as chips before the rest are counted. */
const CHIP_LIMIT = 4

export function DocumentPicker({
  documents,
  picked,
  onChange,
}: {
  documents: Document[]
  picked: string[]
  onChange: (ids: string[]) => void
}) {
  const [open, setOpen] = useState(false)
  const [filter, setFilter] = useState("")
  const [search, setSearch] = useState("")
  const box = useRef<HTMLDivElement>(null)

  // A click anywhere else, or Escape, closes the popover. Without this it
  // stays open behind whatever the user clicks next
  useEffect(() => {
    if (!open) return
    function onPointerDown(event: MouseEvent) {
      if (!box.current?.contains(event.target as Node)) setOpen(false)
    }
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") setOpen(false)
    }
    document.addEventListener("mousedown", onPointerDown)
    document.addEventListener("keydown", onKey)
    return () => {
      document.removeEventListener("mousedown", onPointerDown)
      document.removeEventListener("keydown", onKey)
    }
  }, [open])

  const { courseNames, labels } = useMemo(() => {
    const courseNames = new Set<string>()
    const labels = new Set<string>()
    for (const document of documents) {
      for (const label of (document.edition_label ?? "").split("; ")) {
        if (!label) continue
        labels.add(label)
        // "Multiple View Geometry, summer 2026" down to the course name, so
        // one entry can select every edition of a course at once
        courseNames.add(label.replace(/,[^,]*$/, ""))
      }
    }
    return { courseNames: [...courseNames].sort(), labels: [...labels].sort() }
  }, [documents])

  const visible = useMemo(() => {
    const needle = search.trim().toLowerCase()
    return documents.filter((document) => {
      if (needle && !document.title.toLowerCase().includes(needle)) return false
      if (!filter) return true
      if (filter === UNFILED) return !document.edition_label
      return document.edition_label?.includes(filter) ?? false
    })
  }, [documents, filter, search])

  const pickedSet = useMemo(() => new Set(picked), [picked])
  const byId = useMemo(
    () => new Map(documents.map((document) => [document.id, document])),
    [documents],
  )

  function toggle(id: string) {
    onChange(picked.includes(id) ? picked.filter((p) => p !== id) : [...picked, id])
  }

  const summary =
    picked.length === 0
      ? "No document picked, searching nothing"
      : `${picked.length} document${picked.length === 1 ? "" : "s"} picked`

  return (
    <div ref={box} className="relative space-y-2">
      <button
        onClick={() => setOpen((was) => !was)}
        className="flex w-full items-center justify-between gap-2 rounded-lg border border-[var(--color-border-subtle)] bg-[var(--color-surface-raised)] px-2.5 py-1.5 text-left text-sm transition-colors hover:border-[var(--color-ink)]"
      >
        <span className={picked.length ? "" : "text-[var(--color-ink-muted)]"}>
          {summary}
        </span>
        <span className="text-[var(--color-ink-muted)]">{open ? "▴" : "▾"}</span>
      </button>

      {picked.length > 0 && (
        <ul className="flex flex-wrap gap-1">
          {picked.slice(0, CHIP_LIMIT).map((id) => (
            <li key={id}>
              <button
                onClick={() => toggle(id)}
                title="Remove from the scope"
                className="inline-flex max-w-[15rem] items-center gap-1 rounded-full bg-[var(--color-accent-soft)] px-2 py-0.5 text-[11px] text-[var(--color-accent)] hover:line-through"
              >
                <span className="truncate">{byId.get(id)?.title ?? "Unknown"}</span>
                <span aria-hidden>&times;</span>
              </button>
            </li>
          ))}
          {picked.length > CHIP_LIMIT && (
            <li className="px-1 py-0.5 text-[11px] text-[var(--color-ink-muted)]">
              and {picked.length - CHIP_LIMIT} more
            </li>
          )}
        </ul>
      )}

      {open && (
        <div className="absolute z-20 mt-1 w-full space-y-2 rounded-[var(--radius-card)] border border-[var(--color-border-subtle)] bg-[var(--color-surface-raised)] p-2.5 shadow-lg shadow-black/5">
          <Input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Search titles"
            autoFocus
          />

          <Select value={filter} onChange={(event) => setFilter(event.target.value)}>
            <option value="">All documents</option>
            {courseNames.map((name) => (
              <option key={name} value={name}>
                {name}, every edition
              </option>
            ))}
            <option value={UNFILED}>{UNFILED}</option>
            {labels.map((label) => (
              <option key={label} value={label}>
                {label}
              </option>
            ))}
          </Select>

          <div className="flex items-center justify-between gap-2">
            <span className="text-xs text-[var(--color-ink-muted)]">
              {picked.length} picked, {visible.length} shown
            </span>
            <div className="flex gap-1">
              <Button
                onClick={() =>
                  onChange([...new Set([...picked, ...visible.map((d) => d.id)])])
                }
                disabled={visible.length === 0}
              >
                Add all shown
              </Button>
              <Button
                variant="ghost"
                onClick={() => onChange([])}
                disabled={picked.length === 0}
              >
                Clear
              </Button>
            </div>
          </div>

          <ul className="max-h-64 space-y-0.5 overflow-y-auto">
            {visible.map((document) => (
              <li key={document.id}>
                <label className="flex cursor-pointer items-start gap-2 rounded-md px-1.5 py-1 text-xs hover:bg-[var(--color-accent-soft)]">
                  <input
                    type="checkbox"
                    checked={pickedSet.has(document.id)}
                    onChange={() => toggle(document.id)}
                    className="mt-0.5 size-3.5 shrink-0 accent-[var(--color-accent)]"
                  />
                  <span className="min-w-0">
                    {document.edition_label && (
                      <span className="text-[var(--color-ink-muted)]">
                        {document.edition_label} &middot;{" "}
                      </span>
                    )}
                    {document.title}
                  </span>
                </label>
              </li>
            ))}
            {visible.length === 0 && (
              <li className="px-1.5 py-2 text-xs text-[var(--color-ink-muted)]">
                Nothing ingested matches this filter.
              </li>
            )}
          </ul>
        </div>
      )}
    </div>
  )
}
