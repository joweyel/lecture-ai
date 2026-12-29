import { useEffect, useState } from "react"

export interface MenuItem {
  label: string
  onSelect: () => void
  /** Draws the item in the warning colour. For destructive actions. */
  danger?: boolean
}

interface Position {
  x: number
  y: number
}

/**
 * Replaces the browser's own menu for whatever it wraps.
 *
 * The menu is positioned at the pointer and fixed to the viewport, so it is
 * not clipped by a scrolling sidebar. It closes on a click anywhere else, on
 * Escape, and on scroll, since a menu pinned to the viewport would otherwise
 * drift away from the row it belongs to.
 */
export function ContextMenu({
  items,
  children,
}: {
  items: MenuItem[]
  children: React.ReactNode
}) {
  const [at, setAt] = useState<Position | null>(null)

  useEffect(() => {
    if (!at) return
    function close() {
      setAt(null)
    }
    function onKey(event: KeyboardEvent) {
      if (event.key === "Escape") close()
    }
    window.addEventListener("mousedown", close)
    window.addEventListener("scroll", close, true)
    window.addEventListener("resize", close)
    window.addEventListener("keydown", onKey)
    return () => {
      window.removeEventListener("mousedown", close)
      window.removeEventListener("scroll", close, true)
      window.removeEventListener("resize", close)
      window.removeEventListener("keydown", onKey)
    }
  }, [at])

  // Nudged back inside the window when opened near an edge, using an estimate
  // rather than a measurement so there is no flash at the wrong position
  const WIDTH = 180
  const height = items.length * 34 + 8
  const left = at ? Math.min(at.x, window.innerWidth - WIDTH - 8) : 0
  const top = at ? Math.min(at.y, window.innerHeight - height - 8) : 0

  return (
    <>
      <div onContextMenu={(event) => {
        event.preventDefault()
        setAt({ x: event.clientX, y: event.clientY })
      }}>
        {children}
      </div>

      {at && (
        <ul
          style={{ left, top, width: WIDTH }}
          // `mousedown` closes the menu, so the click that chooses an item
          // has to be stopped from reaching the window listener first
          onMouseDown={(event) => event.stopPropagation()}
          className="fixed z-50 rounded-lg border border-[var(--color-border-subtle)] bg-[var(--color-surface-raised)] p-1 text-sm shadow-lg shadow-black/10"
        >
          {items.map((item) => (
            <li key={item.label}>
              <button
                onClick={() => {
                  setAt(null)
                  item.onSelect()
                }}
                className={`w-full rounded-md px-2.5 py-1.5 text-left transition-colors ${
                  item.danger
                    ? "text-[var(--color-bad)] hover:bg-[var(--color-bad-soft)]"
                    : "hover:bg-[var(--color-accent-soft)]"
                }`}
              >
                {item.label}
              </button>
            </li>
          ))}
        </ul>
      )}
    </>
  )
}
