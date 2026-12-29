/** Query keys in one place, so an invalidation cannot miss a cache by typo. */
export const keys = {
  universities: ["universities"] as const,
  courses: ["courses"] as const,
  editions: ["editions"] as const,
  editionDocuments: (editionId: string) => ["editions", editionId, "documents"] as const,
  documents: ["documents"] as const,
  documentStatus: (documentId: string) => ["documents", documentId, "status"] as const,
  conversations: ["conversations"] as const,
  conversation: (conversationId: string) => ["conversations", conversationId] as const,
}
