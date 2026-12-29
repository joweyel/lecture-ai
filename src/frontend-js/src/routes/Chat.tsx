import { useEffect, useState } from "react"
import type { Source } from "../api/types"
import { ApiError } from "../api/client"
import { useAsk } from "../hooks/useChat"
import {
  useConversation,
  useConversations,
  useDeleteConversation,
  useRenameConversation,
} from "../hooks/useConversations"
import { ChatInput } from "../components/chat/ChatInput"
import { Message, type Turn } from "../components/chat/Message"
import { ScopePicker } from "../components/scope/ScopePicker"
import { RetrievalSettings } from "../components/scope/RetrievalSettings"
import { DocumentViewer } from "../components/viewer/DocumentViewer"
import { Button, Spinner } from "../components/ui/Primitives"
import { ContextMenu } from "../components/ui/ContextMenu"
import {
  DEFAULT_RETRIEVAL,
  EMPTY_SCOPE,
  type Retrieval,
  type Scope,
} from "../components/scope/types"

export default function Chat() {
  const [turns, setTurns] = useState<Turn[]>([])
  const [conversationId, setConversationId] = useState<string | null>(null)
  const [scope, setScope] = useState<Scope>(EMPTY_SCOPE)
  const [retrieval, setRetrieval] = useState<Retrieval>(DEFAULT_RETRIEVAL)
  const [viewing, setViewing] = useState<Source | null>(null)
  const [panel, setPanel] = useState<"scope" | "retrieval">("scope")

  const conversations = useConversations()
  const history = useConversation(conversationId)
  const removeConversation = useDeleteConversation()
  const renameConversation = useRenameConversation()
  // Which row is showing its title as an editable field
  const [renaming, setRenaming] = useState<string | null>(null)
  const ask = useAsk()

  // Opening an earlier conversation replaces the transcript with its turns
  useEffect(() => {
    if (!conversationId || !history.data) return
    setTurns(
      history.data.map((turn) => ({
        question: turn.question,
        answer: turn.answer,
        sources: turn.sources,
        citations: turn.citations,
      })),
    )
  }, [conversationId, history.data])

  function startNew() {
    setConversationId(null)
    setTurns([])
  }

  async function send(question: string) {
    // Shown immediately: the request takes seconds and an empty view reads
    // as a hang
    setTurns((previous) => [
      ...previous,
      { question, answer: null, sources: [], citations: [] },
    ])

    try {
      const response = await ask.mutateAsync({
        question,
        conversation_id: conversationId,
        ...retrieval,
        document_ids: scope.mode === "documents" ? scope.documentIds : null,
        course_id: scope.mode === "course" ? scope.courseId : null,
        edition_id: scope.mode === "course" ? scope.editionId : null,
        weeks: scope.mode === "course" && scope.weeks.length ? scope.weeks : null,
      })
      setConversationId(response.conversation_id)
      setTurns((previous) =>
        previous.map((turn, index) =>
          index === previous.length - 1
            ? {
                ...turn,
                answer: response.answer,
                sources: response.sources,
                citations: response.citations,
              }
            : turn,
        ),
      )
    } catch (cause) {
      // A stale conversation id would otherwise 404 every later question too
      if (cause instanceof ApiError && cause.status === 404) setConversationId(null)
      const message = cause instanceof Error ? cause.message : String(cause)
      setTurns((previous) =>
        previous.map((turn, index) =>
          index === previous.length - 1 ? { ...turn, error: message } : turn,
        ),
      )
    }
  }

  const scopeSummary =
    scope.mode === "everything"
      ? "everything"
      : scope.mode === "course"
        ? scope.courseId
          ? "one course"
          : "no course picked"
        : `${scope.documentIds.length} document${scope.documentIds.length === 1 ? "" : "s"}`

  return (
    <div className="flex h-full">
      <aside className="hidden w-60 shrink-0 flex-col border-r border-[var(--color-border-subtle)] lg:flex">
        <div className="p-2.5">
          <Button variant="primary" onClick={startNew} className="w-full">
            New conversation
          </Button>
        </div>
        <ul className="min-h-0 flex-1 space-y-0.5 overflow-y-auto px-2 pb-2">
          {(conversations.data ?? []).map((conversation) => (
            <li key={conversation.conversation_id}>
              <ContextMenu
                items={[
                  {
                    label: "Rename",
                    onSelect: () => setRenaming(conversation.conversation_id),
                  },
                  {
                    label: "Delete",
                    danger: true,
                    onSelect: () => {
                      removeConversation.mutate(conversation.conversation_id)
                      if (conversationId === conversation.conversation_id) startNew()
                    },
                  },
                ]}
              >
                {renaming === conversation.conversation_id ? (
                  <form
                    onSubmit={(event) => {
                      event.preventDefault()
                      const title = new FormData(event.currentTarget)
                        .get("title")
                        ?.toString()
                        .trim()
                      if (title) {
                        renameConversation.mutate({
                          conversationId: conversation.conversation_id,
                          title,
                        })
                      }
                      setRenaming(null)
                    }}
                  >
                    <input
                      name="title"
                      defaultValue={conversation.title}
                      autoFocus
                      // A rename is confirmed by Enter and abandoned by
                      // clicking away or pressing Escape
                      onBlur={() => setRenaming(null)}
                      onKeyDown={(event) => {
                        if (event.key === "Escape") setRenaming(null)
                      }}
                      className="w-full rounded-lg border border-[var(--color-accent)] bg-[var(--color-surface-raised)] px-2.5 py-1.5 text-xs"
                    />
                  </form>
                ) : (
                  <button
                    onClick={() => setConversationId(conversation.conversation_id)}
                    title="Right-click to rename or delete"
                    className={`w-full rounded-lg px-2.5 py-1.5 text-left text-xs transition-colors ${
                      conversationId === conversation.conversation_id
                        ? "bg-[var(--color-accent-soft)] font-medium text-[var(--color-accent)]"
                        : "hover:bg-[var(--color-accent-soft)]"
                    }`}
                  >
                    <span className="block truncate">{conversation.title}</span>
                    <span className="text-[var(--color-ink-muted)]">
                      {conversation.questions} question
                      {conversation.questions === 1 ? "" : "s"}
                    </span>
                  </button>
                )}
              </ContextMenu>
            </li>
          ))}
          {conversations.isLoading && (
            <li className="px-2 py-2">
              <Spinner />
            </li>
          )}
        </ul>
      </aside>

      <section className="flex min-w-0 flex-1 flex-col">
        <div className="min-h-0 flex-1 overflow-y-auto">
          <div className="mx-auto max-w-3xl space-y-6 px-5 py-6">
            {turns.length === 0 && (
              <div className="pt-16 text-center">
                <p className="text-sm text-[var(--color-ink-muted)]">
                  Ask about your lecture material. Every answer names the sources it
                  used, and a source opens the slide it came from.
                </p>
              </div>
            )}
            {turns.map((turn, index) => (
              <Message key={index} turn={turn} onOpenSource={setViewing} />
            ))}
            {ask.isPending && (
              <Spinner
                label={
                  retrieval.retrieval_mode === "none"
                    ? "Writing the answer"
                    : `Searching your material, ${retrieval.retrieval_mode}`
                }
              />
            )}
          </div>
        </div>

        <ChatInput
          onSend={send}
          busy={ask.isPending}
          placeholder={`Ask about your lecture material, searching ${scopeSummary}`}
        />
      </section>

      <aside className="hidden w-72 shrink-0 flex-col border-l border-[var(--color-border-subtle)] xl:flex">
        <div className="flex gap-1 border-b border-[var(--color-border-subtle)] p-2">
          {(["scope", "retrieval"] as const).map((name) => (
            <button
              key={name}
              onClick={() => setPanel(name)}
              className={`flex-1 rounded-lg px-2 py-1 text-xs font-medium capitalize transition-colors ${
                panel === name
                  ? "bg-[var(--color-accent-soft)] text-[var(--color-accent)]"
                  : "text-[var(--color-ink-muted)] hover:bg-[var(--color-accent-soft)]"
              }`}
            >
              {name}
            </button>
          ))}
        </div>
        <div className="min-h-0 flex-1 overflow-y-auto p-3">
          {panel === "scope" ? (
            <ScopePicker scope={scope} onChange={setScope} />
          ) : (
            <RetrievalSettings value={retrieval} onChange={setRetrieval} />
          )}
        </div>
      </aside>

      {viewing && <DocumentViewer source={viewing} onClose={() => setViewing(null)} />}
    </div>
  )
}
