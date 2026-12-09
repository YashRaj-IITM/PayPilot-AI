// The API is always on the same origin: Flask serves the built app, and in
// development Vite proxies /api to Flask (see vite.config.js). That also lets
// the private demo-session cookie work. Override with VITE_API_URL only for
// a separately hosted API (demo sessions then need extra cookie setup).
export const API_BASE = (import.meta.env.VITE_API_URL || '/api').replace(/\/$/, '')

export async function api(path, { method = 'GET', body } = {}) {
  let response
  try {
    response = await fetch(`${API_BASE}${path}`, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : {},
      body: body ? JSON.stringify(body) : undefined,
    })
  } catch {
    const error = new Error(`Can't reach the PayPilot server at ${API_BASE}.`)
    error.data = {}
    error.status = 0
    throw error
  }

  const data = await response.json().catch(() => ({}))
  if (!response.ok || data.success === false) {
    const error = new Error(data.error || `Request failed (${response.status})`)
    error.data = data
    error.status = response.status
    throw error
  }
  return data
}

export const money = (value, currency = 'USD') =>
  value === null || value === undefined
    ? '—'
    : new Intl.NumberFormat('en-US', { style: 'currency', currency })
        .format(Number(value))

export const storage = {
  get(key) {
    try { return window.sessionStorage.getItem(key) } catch { return null }
  },
  set(key, value) {
    try { window.sessionStorage.setItem(key, value) } catch { /* storage unavailable */ }
  },
  local(key) {
    try { return window.localStorage.getItem(key) } catch { return null }
  },
  setLocal(key, value) {
    try { window.localStorage.setItem(key, value) } catch { /* storage unavailable */ }
  },
  remove(key) {
    try { window.sessionStorage.removeItem(key) } catch { /* storage unavailable */ }
  },
}

// Theme: "light" | "dark" | "system". Only a data attribute on <html>
// changes; the case, invoice data and payment state are untouched.
export function applyTheme(choice) {
  const dark = choice === 'dark' ||
    (choice === 'system' && window.matchMedia?.('(prefers-color-scheme: dark)').matches)
  document.documentElement.dataset.theme = dark ? 'dark' : 'light'
}
