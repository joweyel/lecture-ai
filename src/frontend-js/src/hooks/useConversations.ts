import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query"
import { api } from "../api/client"
import type { ConversationInfo, ConversationTurn } from "../api/types"
import { keys } from "./keys"

export function useConversations() {
  return useQuery({
    queryKey: keys.conversations,
    queryFn: () => api.get<ConversationInfo[]>("/chat/conversations"),
  })
}

/** Every turn of one conversation, for replaying it into the chat view. */
export function useConversation(conversationId: string | null) {
  return useQuery({
    queryKey: keys.conversation(conversationId ?? ""),
    queryFn: () => api.get<ConversationTurn[]>(`/chat/conversations/${conversationId}`),
    enabled: Boolean(conversationId),
  })
}

export function useRenameConversation() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: ({ conversationId, title }: { conversationId: string; title: string }) =>
      api.patch<void>(`/chat/conversations/${conversationId}`, { title }),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.conversations }),
  })
}

export function useDeleteConversation() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (conversationId: string) =>
      api.delete<void>(`/chat/conversations/${conversationId}`),
    onSuccess: () => client.invalidateQueries({ queryKey: keys.conversations }),
  })
}
