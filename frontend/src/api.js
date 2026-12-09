// Thin API client: adds the JWT, refreshes it once on 401, and turns
// Django REST Framework error payloads into readable messages.

// "/api" (same origin, via the Nginx proxy) or a full URL such as
// https://clipstream-api.<region>.azurecontainerapps.io/api when hosted on Static Web Apps.
export const API_BASE = (import.meta.env.VITE_API_BASE_URL || '/api').replace(/\/$/, '')
const TOKENS_KEY = 'clipstream.tokens'

export function getTokens() {
  try {
    return JSON.parse(localStorage.getItem(TOKENS_KEY))
  } catch {
    return null
  }
}

export function setTokens(tokens) {
  try {
    if (tokens) localStorage.setItem(TOKENS_KEY, JSON.stringify(tokens))
    else localStorage.removeItem(TOKENS_KEY)
  } catch {
    /* storage unavailable (private mode) - session will not persist */
  }
}

export function extractMessage(data) {
  if (!data) return ''
  if (typeof data === 'string') return data.slice(0, 200)
  if (data.detail) return String(data.detail)
  const first = Object.entries(data)[0]
  if (!first) return ''
  const [field, value] = first
  const text = Array.isArray(value) ? value.join(' ') : typeof value === 'object' ? extractMessage(value) : value
  return field === 'non_field_errors' ? text : `${field}: ${text}`
}

export class ApiError extends Error {
  constructor(status, data) {
    super(extractMessage(data) || `Request failed (${status})`)
    this.status = status
    this.data = data
  }
}

async function refreshAccessToken() {
  const tokens = getTokens()
  if (!tokens?.refresh) return null
  const response = await fetch(`${API_BASE}/auth/token/refresh/`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ refresh: tokens.refresh }),
  })
  if (!response.ok) {
    setTokens(null)
    window.dispatchEvent(new Event('auth:logout'))
    return null
  }
  const data = await response.json()
  setTokens({ ...tokens, access: data.access })
  return data.access
}

export async function api(path, { method = 'GET', body, auth = true } = {}) {
  const url = path.startsWith('http') ? path : `${API_BASE}${path}`
  const send = (token) =>
    fetch(url, {
      method,
      headers: {
        ...(body !== undefined ? { 'Content-Type': 'application/json' } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: body !== undefined ? JSON.stringify(body) : undefined,
    })

  const token = auth ? getTokens()?.access : null
  let response = await send(token)
  if (response.status === 401 && token) {
    // Access token expired: refresh once, or retry anonymously if refresh fails.
    response = await send(await refreshAccessToken())
  }

  const text = await response.text()
  let data = null
  if (text) {
    try {
      data = JSON.parse(text)
    } catch {
      data = text
    }
  }
  if (!response.ok) throw new ApiError(response.status, data)
  return data
}

// Direct browser -> Azure Blob Storage upload using the SAS URL from the API.
// XMLHttpRequest is used (not fetch) because it reports upload progress.
export function uploadToBlob(sasUrl, blob, contentType, onProgress) {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest()
    xhr.open('PUT', sasUrl)
    xhr.setRequestHeader('x-ms-blob-type', 'BlockBlob')
    xhr.setRequestHeader('Content-Type', contentType)
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable && onProgress) onProgress(Math.round((event.loaded / event.total) * 100))
    }
    xhr.onload = () =>
      xhr.status >= 200 && xhr.status < 300 ? resolve() : reject(new Error(`Storage upload failed (${xhr.status})`))
    xhr.onerror = () => reject(new Error('Network error while uploading. Check the storage CORS settings.'))
    xhr.send(blob)
  })
}
