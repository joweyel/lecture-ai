import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { api } from "../api/client"
import type { Document, DocumentStatus } from "../api/types"
import { keys } from "./keys"

/** Statuses that will not change again without someone acting. */
const SETTLED = new Set(["done", "failed"])

export function useDocuments() {
  return useQuery({
    queryKey: keys.documents,
    queryFn: () => api.get<Document[]>("/documents?include_edition=true"),
  })
}

/**
 * Poll one document while it is being ingested.
 *
 * Polling stops on `done` or `failed`, so a finished document costs nothing.
 * Streamlit needed a fragment for this and the fragment reran alone, which
 * is what left its status glyph stale; here the cache is shared, so the
 * document list updates with it.
 */
export function useDocumentStatus(documentId: string | undefined) {
  const client = useQueryClient()
  return useQuery({
    queryKey: keys.documentStatus(documentId ?? ""),
    queryFn: async () => {
      const status = await api.get<DocumentStatus>(`/documents/${documentId}/status`)
      // The list carries a status column of its own, so refresh it when this
      // one settles rather than leaving the table behind
      if (SETTLED.has(status.status)) {
        client.invalidateQueries({ queryKey: keys.documents })
      }
      return status
    },
    enabled: Boolean(documentId),
    refetchInterval: (query) =>
      query.state.data && SETTLED.has(query.state.data.status) ? false : 2000,
  })
}

export interface UploadFields {
  file: File
  title: string
  source_type: string
  edition_id?: string | null
  role?: string | null
  week?: number | null
}

export function useUploadDocument() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (fields: UploadFields) => {
      const form = new FormData()
      form.append("file", fields.file)
      form.append("title", fields.title)
      form.append("source_type", fields.source_type)
      // Empty strings would fail validation, so optional fields are omitted
      if (fields.edition_id) form.append("edition_id", fields.edition_id)
      if (fields.role) form.append("role", fields.role)
      if (fields.week != null) form.append("week", String(fields.week))
      return api.upload<Document>("/documents/upload", form)
    },
    onSuccess: () => client.invalidateQueries({ queryKey: keys.documents }),
  })
}

export function useIngestDocument() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (documentId: string) =>
      api.post<DocumentStatus>(`/documents/${documentId}/ingest`),
    onSuccess: (_status, documentId) => {
      client.invalidateQueries({ queryKey: keys.documentStatus(documentId) })
      client.invalidateQueries({ queryKey: keys.documents })
    },
  })
}

export function useDeleteDocument() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (documentId: string) => api.delete<void>(`/documents/${documentId}`),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.documents }),
  })
}

/** The raw file, for the viewer. Markdown is read as text, PDFs by URL. */
export async function fetchDocumentText(documentId: string): Promise<string> {
  const response = await fetch(api.fileUrl(documentId))
  if (!response.ok) throw new Error(`Could not read the document: ${response.status}`)
  return response.text()
}
