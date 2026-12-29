/**
 * The one place that talks to the backend.
 *
 * The base URL comes from the environment rather than being hardcoded, so
 * the same build runs against a local backend or one hosted elsewhere.
 */

const BASE: string = import.meta.env.VITE_API_URL ?? "http://localhost:5000"

/** An error carrying the status, so callers can branch on 404 without parsing. */
export class ApiError extends Error {
  readonly status: number

  constructor(status: number, message: string) {
    super(message)
    this.name = "ApiError"
    this.status = status
  }
}

/**
 * FastAPI puts the message in `detail`, which is a string for an HTTPException
 * and a list of objects for a validation error. Both end up readable.
 */
async function messageOf(response: Response): Promise<string> {
  let body: unknown
  try {
    body = await response.json()
  } catch {
    return response.statusText || `HTTP ${response.status}`
  }
  const detail = (body as { detail?: unknown }).detail
  if (typeof detail === "string") return detail
  if (Array.isArray(detail)) {
    return detail
      .map((item) => {
        const entry = item as { loc?: unknown[]; msg?: string }
        const where = entry.loc?.slice(1).join(".") ?? ""
        return where ? `${where}: ${entry.msg}` : (entry.msg ?? "invalid")
      })
      .join("; ")
  }
  return response.statusText || `HTTP ${response.status}`
}

async function request<T>(
  method: string,
  path: string,
  options: { json?: unknown; body?: BodyInit } = {},
): Promise<T> {
  const init: RequestInit = { method }
  if (options.json !== undefined) {
    init.headers = { "Content-Type": "application/json" }
    init.body = JSON.stringify(options.json)
  } else if (options.body !== undefined) {
    // FormData sets its own boundary, so no Content-Type here
    init.body = options.body
  }

  let response: Response
  try {
    response = await fetch(`${BASE}${path}`, init)
  } catch (cause) {
    // A CORS rejection and a dead backend look identical from here, so the
    // message names both rather than guessing
    throw new ApiError(
      0,
      `Cannot reach the backend at ${BASE}. It may be down, or not allowing this origin.`,
    )
  }

  if (!response.ok) throw new ApiError(response.status, await messageOf(response))
  if (response.status === 204) return undefined as T
  return (await response.json()) as T
}

export const api = {
  get: <T>(path: string) => request<T>("GET", path),
  post: <T>(path: string, json?: unknown) => request<T>("POST", path, { json }),
  patch: <T>(path: string, json: unknown) => request<T>("PATCH", path, { json }),
  put: <T>(path: string, json?: unknown) => request<T>("PUT", path, { json }),
  delete: <T>(path: string) => request<T>("DELETE", path),
  upload: <T>(path: string, body: FormData) => request<T>("POST", path, { body }),
  /** For the viewer, which needs the URL itself rather than the content. */
  fileUrl: (documentId: string) => `${BASE}/documents/${documentId}/file`,
  baseUrl: BASE,
}
