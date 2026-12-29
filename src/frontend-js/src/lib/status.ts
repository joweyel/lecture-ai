import type { IngestionStatus } from "../api/types"

/** Which badge colour a status earns. Shared by the table and the progress panel. */
export function statusTone(
  status: IngestionStatus,
): "good" | "bad" | "neutral" | "busy" {
  if (status === "done") return "good"
  if (status === "failed") return "bad"
  if (status === "pending") return "neutral"
  return "busy"
}

/** Where each phase sits in the pipeline, for the progress bar. Even quarters:
 *  the bar reports the phase, not elapsed time. */
export const PHASE: Record<IngestionStatus, number> = {
  pending: 5,
  extracting: 30,
  chunking: 55,
  embedding: 80,
  done: 100,
  failed: 100,
}
