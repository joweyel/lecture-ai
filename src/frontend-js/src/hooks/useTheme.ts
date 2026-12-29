import { useCallback, useEffect, useState } from "react"

export type Theme = "light" | "dark"

/** What index.html already applied before first paint, so there is no flash. */
function currentTheme(): Theme {
  return document.documentElement.classList.contains("dark") ? "dark" : "light"
}

export function useTheme(): { theme: Theme; toggle: () => void } {
  const [theme, setTheme] = useState<Theme>(currentTheme)

  useEffect(() => {
    document.documentElement.classList.toggle("dark", theme === "dark")
    localStorage.setItem("theme", theme)
  }, [theme])

  const toggle = useCallback(() => {
    setTheme((previous) => (previous === "dark" ? "light" : "dark"))
  }, [])

  return { theme, toggle }
}
