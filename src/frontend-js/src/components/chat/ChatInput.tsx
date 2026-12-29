import { useState, type KeyboardEvent } from "react"

export function ChatInput({
  onSend,
  busy,
  placeholder,
}: {
  onSend: (question: string) => void
  busy: boolean
  placeholder: string
}) {
  const [value, setValue] = useState("")

  function send() {
    const question = value.trim()
    if (!question || busy) return
    onSend(question)
    setValue("")
  }

  // Enter sends, shift-enter breaks the line, which is what a chat box does
  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault()
      send()
    }
  }

  return (
    <div className="flex items-end gap-2 border-t border-[var(--color-border-subtle)] bg-[var(--color-surface-raised)] p-3">
      <textarea
        value={value}
        onChange={(event) => setValue(event.target.value)}
        onKeyDown={onKeyDown}
        rows={1}
        placeholder={placeholder}
        className="max-h-40 min-h-[2.5rem] flex-1 resize-y rounded-xl border border-[var(--color-border-subtle)] bg-[var(--color-surface)] px-3.5 py-2 text-[0.95rem] focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)]"
      />
      <button
        onClick={send}
        disabled={busy || value.trim().length === 0}
        className="rounded-xl bg-[var(--color-accent)] px-4 py-2 text-sm font-medium text-white transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
      >
        {busy ? "Asking" : "Ask"}
      </button>
    </div>
  )
}
