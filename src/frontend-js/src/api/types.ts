/**
 * Mirrors the backend's Pydantic schemas, taken from /openapi.json.
 *
 * Hand written rather than generated: the surface is small enough to read,
 * and a generated file would bury the few fields that matter in 35 schemas
 * of CRUD. Regenerate by eye when the backend's schemas change.
 */

export type IngestionStatus =
  | "pending"
  | "extracting"
  | "chunking"
  | "embedding"
  | "done"
  | "failed"

export type SourceType =
  | "slides"
  | "lecture_transcript"
  | "exercise_sheet"
  | "exercise_solution"
  | "textbook"
  | "lecture_notes"
  | "paper"
  | "article"
  | "other"

export type MaterialRole = "primary" | "supplementary"
export type TermSeason = "winter" | "summer"
export type Lang = "de" | "en"

export type RetrievalMode = "none" | "dense" | "keyword" | "hybrid" | "agentic"
export type PromptVariant =
  | "permissive"
  | "strict"
  | "few_shot"
  | "chain_of_thought"

/** A chunk the answer may cite. `locator` says how to read `pages`. */
export interface Source {
  chunk_id: string
  document_id: string
  document_title: string
  chunk_index: number
  /** Page numbers, or the first and last line when `locator` is "line". */
  pages: number[]
  /** "page" or "line". Absent is read as "page". */
  locator?: string
  content: string
  score?: number
  vector_rank?: number | null
  text_rank?: number | null
  rerank_score?: number | null
  /** True when the chunk came from an earlier turn rather than this search. */
  carried?: boolean
}

export interface ChatRequest {
  question: string
  conversation_id?: string | null
  retrieval_mode?: RetrievalMode
  normalize_query?: boolean
  top_k?: number
  candidates?: number
  rerank?: boolean
  agentic?: boolean
  gate?: boolean
  model?: string | null
  temperature?: number | null
  prompt_variant?: PromptVariant
  document_ids?: string[] | null
  edition_id?: string | null
  course_id?: string | null
  weeks?: number[] | null
  run_tag?: string | null
}

export interface ChatResponse {
  id: string
  conversation_id: string
  answer: string
  retrieval_mode: RetrievalMode
  agentic: boolean
  model: string
  temperature: number | null
  prompt_variant: string
  search_query: string | null
  top_k: number
  candidates: number
  sources: Source[]
  /** The source numbers the answer rests on, 1-based into `sources`. */
  citations: number[]
}

export interface ConversationInfo {
  conversation_id: string
  title: string
  updated_at: string
  questions: number
}

export interface ConversationTurn {
  question: string
  answer: string
  created_at: string
  sources: Source[]
  citations: number[]
}

export interface Document {
  id: string
  title: string
  source_type: SourceType
  origin?: string | null
  language?: Lang | null
  author?: string | null
  created_date?: string | null
  file_path: string
  content_hash: string
  status: IngestionStatus
  error?: string | null
  ingested_at?: string | null
  created_at: string
  /** "Course name, season year", joined by "; " when a document is in more
   * than one edition. Only filled when ?include_edition=true. */
  edition_label?: string | null
}

export interface DocumentStatus {
  id: string
  status: IngestionStatus
  error?: string | null
  ingested_at?: string | null
  chunk_count: number
}

export interface University {
  id: string
  name: string
}

export interface Course {
  id: string
  name: string
  code?: string | null
  university_id: string
}

export interface Edition {
  id: string
  course_id: string
  year: number
  season: TermSeason
  lecturer?: string | null
  created_at: string
}

/** The join row: which document sits in which edition, in which role. */
export interface LectureDocument {
  document_id: string
  edition_id?: string
  role: MaterialRole
  week?: number | null
}
