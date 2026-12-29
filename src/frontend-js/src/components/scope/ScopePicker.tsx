import { useMemo } from "react"
import { useCourses, useEditions, useEditionDocuments } from "../../hooks/useTaxonomy"
import { useDocuments } from "../../hooks/useDocuments"
import { Field, Select } from "../ui/Primitives"
import { DocumentPicker } from "./DocumentPicker"
import type { Scope, ScopeMode } from "./types"

const MODES: { value: ScopeMode; label: string }[] = [
  { value: "everything", label: "Everything" },
  { value: "course", label: "Course" },
  { value: "documents", label: "Documents" },
]

export function ScopePicker({
  scope,
  onChange,
}: {
  scope: Scope
  onChange: (scope: Scope) => void
}) {
  const courses = useCourses()
  const editions = useEditions()
  const documents = useDocuments()

  const courseName = useMemo(
    () => new Map((courses.data ?? []).map((course) => [course.id, course.name])),
    [courses.data],
  )

  const editionsOfCourse = (courses.data ?? []).length
    ? (editions.data ?? []).filter((edition) => edition.course_id === scope.courseId)
    : []

  // Which weeks the chosen edition actually has material in, so the picker
  // offers those rather than a fixed 1 to 14
  const assignments = useEditionDocuments(scope.editionId ?? undefined)
  const weeksAvailable = useMemo(() => {
    const weeks = new Set<number>()
    for (const row of assignments.data ?? []) {
      if (row.week != null) weeks.add(row.week)
    }
    return [...weeks].sort((a, b) => a - b)
  }, [assignments.data])

  const ingested = (documents.data ?? []).filter((d) => d.status === "done")

  function setMode(mode: ScopeMode) {
    onChange({ ...scope, mode })
  }

  return (
    <div className="space-y-3">
      <div className="flex gap-1 rounded-lg bg-[var(--color-accent-soft)] p-1">
        {MODES.map((mode) => (
          <button
            key={mode.value}
            onClick={() => setMode(mode.value)}
            className={`flex-1 rounded-md px-2 py-1 text-xs font-medium transition-colors ${
              scope.mode === mode.value
                ? "bg-[var(--color-surface-raised)] text-[var(--color-accent)] shadow-sm"
                : "text-[var(--color-ink-muted)]"
            }`}
          >
            {mode.label}
          </button>
        ))}
      </div>

      {scope.mode === "everything" && (
        <p className="text-xs text-[var(--color-ink-muted)]">
          Searches all ingested material, including books that belong to no course.
        </p>
      )}

      {scope.mode === "course" && (
        <div className="space-y-2.5">
          <Field label="Course">
            <Select
              value={scope.courseId ?? ""}
              onChange={(event) =>
                onChange({
                  ...scope,
                  courseId: event.target.value || null,
                  editionId: null,
                  weeks: [],
                })
              }
            >
              <option value="">Pick a course</option>
              {(courses.data ?? []).map((course) => (
                <option key={course.id} value={course.id}>
                  {course.name}
                </option>
              ))}
            </Select>
          </Field>

          <Field
            label="Lecture edition"
            hint="Material assigned to no edition is never in scope here"
          >
            <Select
              value={scope.editionId ?? ""}
              disabled={!scope.courseId}
              onChange={(event) =>
                onChange({ ...scope, editionId: event.target.value || null, weeks: [] })
              }
            >
              <option value="">All editions</option>
              {editionsOfCourse.map((edition) => (
                <option key={edition.id} value={edition.id}>
                  {courseName.get(edition.course_id)}, {edition.season} {edition.year}
                </option>
              ))}
            </Select>
          </Field>

          {weeksAvailable.length > 0 && (
            <Field label="Weeks" hint="None picked means every week">
              <div className="flex flex-wrap gap-1">
                {weeksAvailable.map((week) => {
                  const on = scope.weeks.includes(week)
                  return (
                    <button
                      key={week}
                      onClick={() =>
                        onChange({
                          ...scope,
                          weeks: on
                            ? scope.weeks.filter((value) => value !== week)
                            : [...scope.weeks, week],
                        })
                      }
                      className={`rounded-md px-2 py-0.5 text-xs ${
                        on
                          ? "bg-[var(--color-accent)] text-white"
                          : "bg-[var(--color-accent-soft)] text-[var(--color-ink-muted)]"
                      }`}
                    >
                      {week}
                    </button>
                  )
                })}
              </div>
            </Field>
          )}
        </div>
      )}

      {scope.mode === "documents" && (
        <Field label="Documents" hint="What is already picked stays picked">
          <DocumentPicker
            documents={ingested}
            picked={scope.documentIds}
            onChange={(documentIds) => onChange({ ...scope, documentIds })}
          />
        </Field>
      )}

    </div>
  )
}
