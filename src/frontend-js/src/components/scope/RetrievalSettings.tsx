import type { RetrievalMode } from "../../api/types"
import { Checkbox, Field, Select } from "../ui/Primitives"
import type { Retrieval } from "./types"

const MODES: { value: RetrievalMode; label: string; hint: string }[] = [
  { value: "none", label: "none", hint: "No retrieval. The model answers from its own knowledge" },
  { value: "dense", label: "dense", hint: "Vector search over the embedded chunks" },
  { value: "keyword", label: "keyword", hint: "BM25 through pg_search" },
  { value: "hybrid", label: "hybrid", hint: "Both, fused with reciprocal rank fusion" },
]

export function RetrievalSettings({
  value,
  onChange,
}: {
  value: Retrieval
  onChange: (next: Retrieval) => void
}) {
  const set = <K extends keyof Retrieval>(key: K, next: Retrieval[K]) =>
    onChange({ ...value, [key]: next })

  const noRetrieval = value.retrieval_mode === "none"

  return (
    <div className="space-y-3">
      <Field
        label="Mode"
        hint={MODES.find((mode) => mode.value === value.retrieval_mode)?.hint}
      >
        <Select
          value={value.retrieval_mode}
          onChange={(event) => set("retrieval_mode", event.target.value as RetrievalMode)}
        >
          {MODES.map((mode) => (
            <option key={mode.value} value={mode.value}>
              {mode.label}
            </option>
          ))}
        </Select>
      </Field>

      <Field label={`Chunks given to the model: ${value.top_k}`}>
        <input
          type="range"
          min={1}
          max={20}
          value={value.top_k}
          disabled={noRetrieval}
          onChange={(event) => set("top_k", Number(event.target.value))}
          className="w-full accent-[var(--color-accent)] disabled:opacity-40"
        />
      </Field>

      <Field label={`Candidates ranked first: ${value.candidates}`}>
        <input
          type="range"
          min={10}
          max={200}
          step={10}
          value={value.candidates}
          disabled={noRetrieval}
          onChange={(event) => set("candidates", Number(event.target.value))}
          className="w-full accent-[var(--color-accent)] disabled:opacity-40"
        />
      </Field>

      <div className="space-y-2 border-t border-[var(--color-border-subtle)] pt-2.5">
        <Checkbox
          label="Rerank"
          checked={value.rerank}
          disabled={noRetrieval}
          onChange={(next) => set("rerank", next)}
          hint="Rescore the candidates with a cross encoder, then keep top_k. Seconds on a gpu, far slower on a cpu"
        />
        <Checkbox
          label="Agentic"
          checked={value.agentic}
          disabled={noRetrieval}
          onChange={(next) => set("agentic", next)}
          hint="Let the model decide whether and how often to search"
        />
        <Checkbox
          label="Rewrite the question"
          checked={value.normalize_query}
          disabled={noRetrieval}
          onChange={(next) => set("normalize_query", next)}
          hint="Resolve a follow-up against the conversation and cut it down to search terms"
        />
        <Checkbox
          label="Refusal gate"
          checked={value.gate}
          onChange={(next) => set("gate", next)}
          hint="Judge whether the sources support the question, and refuse rather than guess"
        />
      </div>
    </div>
  )
}
