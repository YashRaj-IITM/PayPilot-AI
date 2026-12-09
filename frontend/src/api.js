// Development: the Flask API runs on port 5000. Production build: Flask
// serves this app, so the API is on the same origin. Override with
// VITE_API_URL=https://paypilot-api.example.com/api if they are separate.
export const API_BASE = (
  import.meta.env.VITE_API_URL ||
  (import.meta.env.DEV ? 'http://127.0.0.1:5000/api' : '/api')
).replace(/\/$/, '')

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
  remove(key) {
    try { window.sessionStorage.removeItem(key) } catch { /* storage unavailable */ }
  },
}
