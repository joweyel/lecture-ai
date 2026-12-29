import type { PromptVariant, RetrievalMode } from "../../api/types"

export type ScopeMode = "everything" | "course" | "documents"

export interface Scope {
  mode: ScopeMode
  courseId: string | null
  editionId: string | null
  weeks: number[]
  documentIds: string[]
}

export const EMPTY_SCOPE: Scope = {
  // Matches the Streamlit mentor, whose radio defaults to the first option.
  // Worth knowing that the eval's questions are course-scoped instead
  mode: "everything",
  courseId: null,
  editionId: null,
  weeks: [],
  documentIds: [],
}

export interface Retrieval {
  retrieval_mode: RetrievalMode
  top_k: number
  candidates: number
  rerank: boolean
  agentic: boolean
  gate: boolean
  normalize_query: boolean
  prompt_variant: PromptVariant
}

export const DEFAULT_RETRIEVAL: Retrieval = {
  retrieval_mode: "hybrid",
  top_k: 5,
  candidates: 20,
  rerank: false,
  agentic: false,
  gate: true,
  normalize_query: true,
  prompt_variant: "permissive",
}
