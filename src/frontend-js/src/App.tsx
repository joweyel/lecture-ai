import { NavLink, Route, Routes } from "react-router-dom"
import Chat from "./routes/Chat"
import Library from "./routes/Library"
import Courses from "./routes/Courses"
import { useTheme } from "./hooks/useTheme"
import { api } from "./api/client"

const TABS = [
  { to: "/", label: "Ask", end: true },
  { to: "/library", label: "Library", end: false },
  { to: "/courses", label: "Courses", end: false },
]

/** The numbered pill from the source page's nav: a ringed circle that fills
 *  with the accent once its section is the active one. */
function TabNumber({ index, active }: { index: number; active: boolean }) {
  return (
    <span
      className={`grid size-[22px] place-items-center rounded-full border-[1.5px] text-[12px] transition-colors ${
        active
          ? "border-[var(--color-accent)] bg-[var(--color-accent)] text-white"
          : "border-[var(--color-border-subtle)] bg-[var(--color-surface-raised)]"
      }`}
    >
      {index}
    </span>
  )
}

export default function App() {
  const { theme, toggle } = useTheme()

  return (
    <div className="flex h-full flex-col">
      {/* Sticky and translucent, so the content scrolls under it rather than
          starting below a solid band */}
      <header className="sticky top-0 z-10 flex items-center gap-5 border-b border-[var(--color-border-subtle)] bg-[var(--color-surface)]/95 px-6 py-2.5 backdrop-blur-[6px]">
        <span className="font-reading text-[19px] font-bold tracking-[-0.3px]">
          Lecture mentor
        </span>

        <nav className="flex gap-1.5">
          {TABS.map((tab, index) => (
            <NavLink
              key={tab.to}
              to={tab.to}
              end={tab.end}
              className={({ isActive }) =>
                `inline-flex items-center gap-2 rounded-full py-[3px] pr-3 pl-[4px] text-sm transition-colors ${
                  isActive
                    ? "bg-[var(--color-accent-soft)] text-[var(--color-accent)]"
                    : "text-[var(--color-ink-muted)] hover:bg-[var(--color-accent-soft)]/60"
                }`
              }
            >
              {({ isActive }) => (
                <>
                  <TabNumber index={index + 1} active={isActive} />
                  {tab.label}
                </>
              )}
            </NavLink>
          ))}
        </nav>

        <div className="ml-auto flex items-center gap-2">
          <span
            className="hidden font-mono text-xs text-[var(--color-ink-muted)] sm:inline"
            title="Where this frontend sends its requests"
          >
            {api.baseUrl}
          </span>
          <button
            onClick={toggle}
            title={theme === "dark" ? "Switch to light" : "Switch to dark"}
            className="rounded-lg border border-[var(--color-border-subtle)] bg-[var(--color-surface-raised)] px-3 py-[5px] text-sm transition-colors hover:border-[var(--color-ink)] hover:bg-[var(--color-accent-soft)]"
          >
            {theme === "dark" ? "☀" : "☾"}
          </button>
        </div>
      </header>

      <main className="min-h-0 flex-1">
        <Routes>
          <Route path="/" element={<Chat />} />
          <Route path="/library" element={<Library />} />
          <Route path="/courses" element={<Courses />} />
        </Routes>
      </main>
    </div>
  )
}
