import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { api } from "../api/client"
import type { Course, Edition, LectureDocument, University } from "../api/types"
import { keys } from "./keys"

export function useUniversities() {
  return useQuery({
    queryKey: keys.universities,
    queryFn: () => api.get<University[]>("/universities"),
  })
}

export function useCourses() {
  return useQuery({
    queryKey: keys.courses,
    queryFn: () => api.get<Course[]>("/courses"),
  })
}

export function useEditions() {
  return useQuery({
    queryKey: keys.editions,
    queryFn: () => api.get<Edition[]>("/editions"),
  })
}

/**
 * Which documents sit in one edition.
 *
 * `mentor.py` fetches this per edition and notes it would need a backend
 * filter once the corpus is larger. The same applies here: with three
 * editions it is three requests, which React Query then caches.
 */
export function useEditionDocuments(editionId: string | undefined) {
  return useQuery({
    queryKey: keys.editionDocuments(editionId ?? ""),
    queryFn: () => api.get<LectureDocument[]>(`/editions/${editionId}/documents`),
    enabled: Boolean(editionId),
  })
}

export function useCreateUniversity() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (name: string) => api.post<University>("/universities", { name }),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.universities }),
  })
}

export function useCreateCourse() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (course: { name: string; code?: string | null; university_id: string }) =>
      api.post<Course>("/courses", course),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.courses }),
  })
}

export function useCreateEdition() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({
      courseId,
      ...edition
    }: {
      courseId: string
      year: number
      season: string
      lecturer?: string | null
    }) => api.post<Edition>(`/courses/${courseId}/editions`, edition),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.editions }),
  })
}

/** Put a document into an edition, with its role and week. */
export function useAssignDocument() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({
      editionId,
      documentId,
      ...assignment
    }: {
      editionId: string
      documentId: string
      role: string
      week?: number | null
    }) => api.put<LectureDocument>(`/editions/${editionId}/documents/${documentId}`, assignment),
    onSuccess: (_result, variables) => {
      client.invalidateQueries({ queryKey: keys.editionDocuments(variables.editionId) })
      client.invalidateQueries({ queryKey: keys.documents })
    },
  })
}
