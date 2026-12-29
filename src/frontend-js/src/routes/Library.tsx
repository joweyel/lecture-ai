import { useMemo, useState } from "react"
import type { SourceType } from "../api/types"
import {
  useDeleteDocument,
  useDocumentStatus,
  useDocuments,
  useIngestDocument,
  useUploadDocument,
} from "../hooks/useDocuments"
import { useCourses, useEditions } from "../hooks/useTaxonomy"
import { Badge, Button, ErrorNote, Field, Input, Select, Spinner } from "../components/ui/Primitives"
import { DocumentTable } from "../components/library/DocumentTable"
import { PHASE, statusTone } from "../lib/status"
import { enumLabel } from "../lib/labels"

const SOURCE_TYPES: SourceType[] = [
  "slides",
  "lecture_transcript",
  "exercise_sheet",
  "exercise_solution",
  "textbook",
  "lecture_notes",
  "paper",
  "article",
  "other",
]

export default function Library() {
  const documents = useDocuments()
  const courses = useCourses()
  const editions = useEditions()
  const upload = useUploadDocument()
  const ingest = useIngestDocument()
  const remove = useDeleteDocument()

  const [file, setFile] = useState<File | null>(null)
  const [title, setTitle] = useState("")
  const [sourceType, setSourceType] = useState<SourceType>("slides")
  const [editionId, setEditionId] = useState("")
  const [week, setWeek] = useState("")
  const [watching, setWatching] = useState<string | undefined>()

  const status = useDocumentStatus(watching)

  const courseName = useMemo(
    () => new Map((courses.data ?? []).map((course) => [course.id, course.name])),
    [courses.data],
  )

  async function submit() {
    if (!file) return
    const created = await upload.mutateAsync({
      file,
      title: title.trim() || file.name.replace(/\.[^.]+$/, ""),
      source_type: sourceType,
      edition_id: editionId || null,
      role: editionId ? "primary" : null,
      week: week ? Number(week) : null,
    })
    setFile(null)
    setTitle("")
    setWeek("")
    // Ingestion runs in the background, so the poll starts straight away
    await ingest.mutateAsync(created.id)
    setWatching(created.id)
  }

  return (
    <div className="mx-auto h-full max-w-[1700px] overflow-y-auto px-6 py-7">
      <div className="grid gap-8 lg:grid-cols-[19rem_minmax(0,1fr)]">
        <section className="space-y-4">
          <h2 className="font-reading text-[22px] font-bold tracking-[-0.2px]">Add material</h2>

          <Field label="File" hint="PDF, or a markdown export">
            <input
              type="file"
              accept=".pdf,.md,.markdown,.txt"
              onChange={(event) => {
                const picked = event.target.files?.[0] ?? null
                setFile(picked)
                if (picked && !title) setTitle(picked.name.replace(/\.[^.]+$/, ""))
              }}
              className="w-full text-xs text-[var(--color-ink-muted)] file:mr-2 file:rounded-lg file:border-0 file:bg-[var(--color-accent-soft)] file:px-3 file:py-1.5 file:text-xs file:text-[var(--color-accent)]"
            />
          </Field>

          <Field label="Title">
            <Input
              value={title}
              onChange={(event) => setTitle(event.target.value)}
              placeholder="Taken from the filename when empty"
            />
          </Field>

          <Field label="Type">
            <Select
              value={sourceType}
              onChange={(event) => setSourceType(event.target.value as SourceType)}
            >
              {SOURCE_TYPES.map((type) => (
                <option key={type} value={type}>
                  {enumLabel(type)}
                </option>
              ))}
            </Select>
          </Field>

          <Field label="Lecture edition" hint="Optional. Books usually belong to none">
            <Select value={editionId} onChange={(event) => setEditionId(event.target.value)}>
              <option value="">No edition</option>
              {(editions.data ?? []).map((edition) => (
                <option key={edition.id} value={edition.id}>
                  {courseName.get(edition.course_id)}, {edition.season} {edition.year}
                </option>
              ))}
            </Select>
          </Field>

          {editionId && (
            <Field label="Week" hint="Optional">
              <Input
                type="number"
                min={1}
                max={20}
                value={week}
                onChange={(event) => setWeek(event.target.value)}
              />
            </Field>
          )}

          <Button
            variant="primary"
            onClick={submit}
            disabled={!file || upload.isPending || ingest.isPending}
            className="w-full"
          >
            {upload.isPending ? "Uploading" : "Upload and ingest"}
          </Button>

          <ErrorNote error={upload.error ?? ingest.error} />

          {watching && status.data && (
            <div className="space-y-1.5 rounded-xl border border-[var(--color-border-subtle)] p-2.5">
              <div className="flex items-center justify-between">
                <span className="text-xs font-medium">Ingesting</span>
                <Badge tone={statusTone(status.data.status)}>{status.data.status}</Badge>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-[var(--color-accent-soft)]">
                <div
                  className="h-full rounded-full bg-[var(--color-accent)] transition-[width] duration-500"
                  style={{ width: `${PHASE[status.data.status]}%` }}
                />
              </div>
              <p className="text-xs text-[var(--color-ink-muted)]">
                {status.data.status === "done"
                  ? `${status.data.chunk_count} chunks`
                  : (status.data.error ?? "Working")}
              </p>
            </div>
          )}
        </section>

        <section className="min-w-0 space-y-3">
          <div className="flex items-baseline justify-between">
            <h2 className="font-reading text-[22px] font-bold tracking-[-0.2px]">Material</h2>
            {documents.isFetching && <Spinner />}
          </div>

          <ErrorNote error={documents.error} />

          <DocumentTable
            documents={documents.data ?? []}
            onIngest={async (document) => {
              await ingest.mutateAsync(document.id)
              setWatching(document.id)
            }}
            onDelete={(document) => {
              if (confirm(`Delete "${document.title}" and its chunks?`)) {
                remove.mutate(document.id)
              }
            }}
          />
        </section>
      </div>
    </div>
  )
}
