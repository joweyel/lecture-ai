import type { ReactNode, SelectHTMLAttributes, InputHTMLAttributes } from "react"

const FOCUS =
  "focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-[var(--color-accent)]"

export function Button({
  children,
  onClick,
  variant = "secondary",
  disabled,
  type = "button",
  title,
  className = "",
}: {
  children: ReactNode
  onClick?: () => void
  variant?: "primary" | "secondary" | "ghost" | "danger"
  disabled?: boolean
  type?: "button" | "submit"
  title?: string
  className?: string
}) {
  const styles = {
    primary:
      "bg-[var(--color-accent)] text-white hover:opacity-90 disabled:opacity-40",
    secondary:
      "border border-[var(--color-border-subtle)] bg-[var(--color-surface-raised)] hover:border-[var(--color-ink)] hover:bg-[var(--color-accent-soft)] disabled:opacity-40",
    ghost: "hover:bg-[var(--color-accent-soft)] disabled:opacity-40",
    danger:
      "border border-transparent text-[var(--color-bad)] hover:bg-[var(--color-bad-soft)] disabled:opacity-40",
  }[variant]

  return (
    <button
      type={type}
      onClick={onClick}
      disabled={disabled}
      title={title}
      className={`rounded-lg px-3 py-1.5 text-sm font-medium transition-colors disabled:cursor-not-allowed ${styles} ${FOCUS} ${className}`}
    >
      {children}
    </button>
  )
}

export function Kicker({ children }: { children: ReactNode }) {
  return (
    <span className="inline-block rounded-md bg-[var(--color-accent-soft)] px-2.5 py-1 text-[13px] font-bold tracking-[0.04em] text-[var(--color-accent)] uppercase">
      {children}
    </span>
  )
}

/** A panel. Hairline border and a tinted fill, never a shadow. */
export function Card({
  children,
  className = "",
}: {
  children: ReactNode
  className?: string
}) {
  return (
    <div
      className={`rounded-[var(--radius-card)] border border-[var(--color-border-subtle)] bg-[var(--color-surface-raised)] p-5 ${className}`}
    >
      {children}
    </div>
  )
}

export function Field({
  label,
  hint,
  children,
}: {
  label: string
  hint?: string
  children: ReactNode
}) {
  return (
    <label className="block space-y-1">
      <span className="text-[11px] font-bold tracking-[0.06em] text-[var(--color-ink-muted)] uppercase">
        {label}
      </span>
      {children}
      {hint && <span className="block text-xs text-[var(--color-ink-muted)]">{hint}</span>}
    </label>
  )
}

const CONTROL =
  "w-full rounded-lg border border-[var(--color-border-subtle)] bg-[var(--color-surface-raised)] px-2.5 py-1.5 text-sm text-[var(--color-ink)]"

export function Select({
  children,
  className = "",
  ...props
}: SelectHTMLAttributes<HTMLSelectElement> & { children: ReactNode }) {
  return (
    // `className` last, so a caller can narrow the width without losing the rest
    <select {...props} className={`${CONTROL} ${FOCUS} ${className}`}>
      {children}
    </select>
  )
}

export function Input({
  className = "",
  ...props
}: InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} className={`${CONTROL} ${FOCUS} ${className}`} />
}

export function Checkbox({
  label,
  checked,
  onChange,
  disabled,
  hint,
}: {
  label: string
  checked: boolean
  onChange: (value: boolean) => void
  disabled?: boolean
  hint?: string
}) {
  return (
    <label
      className={`flex items-start gap-2 text-sm ${disabled ? "opacity-40" : "cursor-pointer"}`}
      title={hint}
    >
      <input
        type="checkbox"
        checked={checked}
        disabled={disabled}
        onChange={(event) => onChange(event.target.checked)}
        className="mt-0.5 size-4 accent-[var(--color-accent)]"
      />
      <span>{label}</span>
    </label>
  )
}

export function Spinner({ label }: { label?: string }) {
  return (
    <span className="inline-flex items-center gap-2 text-sm text-[var(--color-ink-muted)]">
      <span className="size-3.5 animate-spin rounded-full border-2 border-[var(--color-border-subtle)] border-t-[var(--color-accent)]" />
      {label}
    </span>
  )
}

export function Badge({
  children,
  tone = "neutral",
}: {
  children: ReactNode
  tone?: "neutral" | "good" | "bad" | "busy"
}) {
  const styles = {
    neutral: "bg-[var(--color-accent-soft)] text-[var(--color-ink-muted)]",
    good: "bg-[var(--color-good-soft)] text-[var(--color-good)]",
    bad: "bg-[var(--color-bad-soft)] text-[var(--color-bad)]",
    busy: "bg-[var(--color-busy-soft)] text-[var(--color-busy)]",
  }[tone]
  return (
    <span
      className={`inline-block rounded-full px-2.5 py-0.5 text-[11px] font-bold tracking-[0.04em] uppercase ${styles}`}
    >
      {children}
    </span>
  )
}

export function ErrorNote({ error }: { error: unknown }) {
  if (!error) return null
  const message = error instanceof Error ? error.message : String(error)
  return (
    <p className="rounded-lg border border-[var(--color-bad)]/40 bg-[var(--color-bad-soft)] px-3 py-2 text-sm text-[var(--color-bad)]">
      {message}
    </p>
  )
}
