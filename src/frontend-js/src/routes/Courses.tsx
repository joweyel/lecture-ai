import { useMemo, useState } from "react"
import {
  useCourses,
  useCreateCourse,
  useCreateEdition,
  useCreateUniversity,
  useEditions,
  useUniversities,
} from "../hooks/useTaxonomy"
import { Button, ErrorNote, Field, Input, Select } from "../components/ui/Primitives"

/** A small form that collapses to a button until it is needed. */
function Panel({
  title,
  children,
}: {
  title: string
  children: React.ReactNode
}) {
  return (
    <section className="space-y-2.5 rounded-xl border border-[var(--color-border-subtle)] bg-[var(--color-surface-raised)] p-3.5">
      <h2 className="font-reading text-[22px] font-bold tracking-[-0.2px]">{title}</h2>
      {children}
    </section>
  )
}

export default function Courses() {
  const universities = useUniversities()
  const courses = useCourses()
  const editions = useEditions()

  const addUniversity = useCreateUniversity()
  const addCourse = useCreateCourse()
  const addEdition = useCreateEdition()

  const [universityName, setUniversityName] = useState("")
  const [course, setCourse] = useState({ name: "", code: "", university_id: "" })
  const [edition, setEdition] = useState({
    courseId: "",
    year: String(new Date().getFullYear()),
    season: "winter",
    lecturer: "",
  })

  const courseName = useMemo(
    () => new Map((courses.data ?? []).map((row) => [row.id, row.name])),
    [courses.data],
  )
  const universityName_ = useMemo(
    () => new Map((universities.data ?? []).map((row) => [row.id, row.name])),
    [universities.data],
  )

  return (
    <div className="mx-auto h-full max-w-6xl overflow-y-auto px-5 py-6">
      <div className="grid gap-5 lg:grid-cols-3">
        <Panel title="University">
          <Field label="Name">
            <Input
              value={universityName}
              onChange={(event) => setUniversityName(event.target.value)}
              placeholder="TU Darmstadt"
            />
          </Field>
          <Button
            variant="primary"
            disabled={!universityName.trim() || addUniversity.isPending}
            onClick={() =>
              addUniversity.mutate(universityName.trim(), {
                onSuccess: () => setUniversityName(""),
              })
            }
          >
            Add university
          </Button>
          <ErrorNote error={addUniversity.error} />
          <ul className="space-y-0.5 text-xs text-[var(--color-ink-muted)]">
            {(universities.data ?? []).map((row) => (
              <li key={row.id}>{row.name}</li>
            ))}
          </ul>
        </Panel>

        <Panel title="Course">
          <Field label="University">
            <Select
              value={course.university_id}
              onChange={(event) =>
                setCourse({ ...course, university_id: event.target.value })
              }
            >
              <option value="">Pick one</option>
              {(universities.data ?? []).map((row) => (
                <option key={row.id} value={row.id}>
                  {row.name}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Name">
            <Input
              value={course.name}
              onChange={(event) => setCourse({ ...course, name: event.target.value })}
              placeholder="3D Computer Vision"
            />
          </Field>
          <Field label="Code" hint="Optional">
            <Input
              value={course.code}
              onChange={(event) => setCourse({ ...course, code: event.target.value })}
              placeholder="IN2228"
            />
          </Field>
          <Button
            variant="primary"
            disabled={!course.name.trim() || !course.university_id || addCourse.isPending}
            onClick={() =>
              addCourse.mutate(
                {
                  name: course.name.trim(),
                  code: course.code.trim() || null,
                  university_id: course.university_id,
                },
                { onSuccess: () => setCourse({ ...course, name: "", code: "" }) },
              )
            }
          >
            Add course
          </Button>
          <ErrorNote error={addCourse.error} />
          <ul className="space-y-0.5 text-xs text-[var(--color-ink-muted)]">
            {(courses.data ?? []).map((row) => (
              <li key={row.id}>
                {row.name}
                {row.code && ` (${row.code})`}
                <span className="opacity-60">
                  {" "}
                  &middot; {universityName_.get(row.university_id)}
                </span>
              </li>
            ))}
          </ul>
        </Panel>

        <Panel title="Lecture edition">
          <Field label="Course">
            <Select
              value={edition.courseId}
              onChange={(event) => setEdition({ ...edition, courseId: event.target.value })}
            >
              <option value="">Pick one</option>
              {(courses.data ?? []).map((row) => (
                <option key={row.id} value={row.id}>
                  {row.name}
                </option>
              ))}
            </Select>
          </Field>
          <div className="grid grid-cols-2 gap-2">
            <Field label="Year">
              <Input
                type="number"
                value={edition.year}
                onChange={(event) => setEdition({ ...edition, year: event.target.value })}
              />
            </Field>
            <Field label="Season">
              <Select
                value={edition.season}
                onChange={(event) => setEdition({ ...edition, season: event.target.value })}
              >
                <option value="winter">winter</option>
                <option value="summer">summer</option>
              </Select>
            </Field>
          </div>
          <Field label="Lecturer" hint="Optional">
            <Input
              value={edition.lecturer}
              onChange={(event) => setEdition({ ...edition, lecturer: event.target.value })}
            />
          </Field>
          <Button
            variant="primary"
            disabled={!edition.courseId || addEdition.isPending}
            onClick={() =>
              addEdition.mutate(
                {
                  courseId: edition.courseId,
                  year: Number(edition.year),
                  season: edition.season,
                  lecturer: edition.lecturer.trim() || null,
                },
                { onSuccess: () => setEdition({ ...edition, lecturer: "" }) },
              )
            }
          >
            Add edition
          </Button>
          <ErrorNote error={addEdition.error} />
          <ul className="space-y-0.5 text-xs text-[var(--color-ink-muted)]">
            {(editions.data ?? []).map((row) => (
              <li key={row.id}>
                {courseName.get(row.course_id)}, {row.season} {row.year}
              </li>
            ))}
          </ul>
        </Panel>
      </div>
    </div>
  )
}
