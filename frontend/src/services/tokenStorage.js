export const AUTH_STORAGE_KEY = 'skillproof.auth.session.v1'

function getStorage(kind) {
  if (typeof window === 'undefined') return null
  try {
    return kind === 'local' ? window.localStorage : window.sessionStorage
  } catch {
    return null
  }
}

function normalizeStoredSession(raw, rememberFallback) {
  if (!raw || typeof raw !== 'object') return null

  const accessToken = typeof raw.access_token === 'string' ? raw.access_token.trim() : ''
  const refreshToken = typeof raw.refresh_token === 'string' ? raw.refresh_token.trim() : ''
  if (!accessToken || !refreshToken) return null

  return {
    access_token: accessToken,
    refresh_token: refreshToken,
    session_id: typeof raw.session_id === 'string' ? raw.session_id : null,
    user: raw.user && typeof raw.user === 'object' ? raw.user : null,
    expires_at: Number.isFinite(raw.expires_at) ? raw.expires_at : null,
    remember: typeof raw.remember === 'boolean' ? raw.remember : rememberFallback,
  }
}

function readFromStorage(storage, rememberFallback) {
  if (!storage) return null
  try {
    const rawText = storage.getItem(AUTH_STORAGE_KEY)
    if (!rawText) return null
    const parsed = JSON.parse(rawText)
    return normalizeStoredSession(parsed, rememberFallback)
  } catch {
    return null
  }
}

export function loadStoredSession() {
  const sessionEntry = readFromStorage(getStorage('session'), false)
  if (sessionEntry) return sessionEntry

  return readFromStorage(getStorage('local'), true)
}

export function saveStoredSession(session, { remember = false } = {}) {
  const useLocal = Boolean(remember)
  const targetStorage = getStorage(useLocal ? 'local' : 'session')
  const otherStorage = getStorage(useLocal ? 'session' : 'local')

  const payload = JSON.stringify({
    access_token: session.access_token,
    refresh_token: session.refresh_token,
    session_id: session.session_id || null,
    user: session.user || null,
    expires_at: Number.isFinite(session.expires_at) ? session.expires_at : null,
    remember: useLocal,
  })

  try {
    otherStorage?.removeItem(AUTH_STORAGE_KEY)
  } catch {
    // Ignore storage removal errors in restricted browser contexts.
  }

  try {
    targetStorage?.setItem(AUTH_STORAGE_KEY, payload)
  } catch {
    // Ignore storage write errors in restricted browser contexts.
  }
}

export function clearStoredSession() {
  for (const kind of ['session', 'local']) {
    try {
      getStorage(kind)?.removeItem(AUTH_STORAGE_KEY)
    } catch {
      // Ignore storage removal errors in restricted browser contexts.
    }
  }
}
