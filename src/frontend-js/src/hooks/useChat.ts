import { useMutation, useQueryClient } from "@tanstack/react-query"
import { api } from "../api/client"
import type { ChatRequest, ChatResponse } from "../api/types"
import { keys } from "./keys"

/**
 * Ask a question.
 *
 * The conversation list is invalidated on success because the backend names
 * a new conversation from its first question, so the title only exists after
 * the answer comes back.
 */
export function useAsk() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (request: ChatRequest) => api.post<ChatResponse>("/chat", request),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.conversations }),
  })
}
