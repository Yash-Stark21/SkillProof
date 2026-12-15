import { computed, onScopeDispose, ref } from 'vue'
import { ApiError, configureAuthHandlers, resetAuthHandlers } from '../services/apiClient'
import * as authApi from '../services/authApi'
import { clearStoredSession, loadStoredSession, saveStoredSession } from '../services/tokenStorage'

function initialModeFromLocation() {
  if (typeof window === 'undefined') return 'login'
  return window.location.pathname === '/signup' ? 'signup' : 'login'
}

function syncUrl(path) {
  if (typeof window === 'undefined') return
  try {
    if (window.location.pathname !== path) {
      window.history.replaceState({}, '', path)
    }
  } catch {
    // Ignore history API restrictions in non-standard environments.
  }
}

function toSafeAuthError(error) {
  if (error instanceof ApiError) {
    return {
      code: error.code,
      message: error.message,
      request_id: error.requestId,
      fields: Array.isArray(error.fields) ? error.fields : [],
      retry_after_seconds:
        typeof error.retryAfterMs === 'number' && error.retryAfterMs > 0
          ? Math.ceil(error.retryAfterMs / 1000)
          : null,
    }
  }

  return {
    code: 'UNEXPECTED_ERROR',
    message: 'Something unexpected interrupted authentication. Please try again.',
    request_id: null,
    fields: [],
    retry_after_seconds: null,
  }
}

export function useAuth() {
  const user = ref(null)
  const sessionId = ref(null)
  const accessToken = ref(null)
  const refreshToken = ref(null)
  const rememberSession = ref(false)
  const isInitializing = ref(false)
  const isSubmitting = ref(false)
  const authError = ref(null)
  const authNotice = ref('')
  const prefilledEmail = ref('')
  const mode = ref(initialModeFromLocation())

  let refreshPromise = null
  let sessionEpoch = 0

  const isAuthenticated = computed(() => Boolean(user.value && accessToken.value))
  const displayLabel = computed(() => user.value?.display_name || user.value?.email || '')

  function applyTokenResponse(tokenData, { remember = false } = {}) {
    const ttlSeconds = Number(tokenData?.expires_in)
    const expiresAt = Date.now() + (Number.isFinite(ttlSeconds) && ttlSeconds > 0 ? ttlSeconds : 900) * 1000

    accessToken.value = tokenData.access_token
    refreshToken.value = tokenData.refresh_token
    sessionId.value = tokenData.session_id || null
    user.value = tokenData.user || null
    rememberSession.value = Boolean(remember)
    authError.value = null
    authNotice.value = ''

    saveStoredSession(
      {
        access_token: accessToken.value,
        refresh_token: refreshToken.value,
        session_id: sessionId.value,
        user: user.value,
        expires_at: expiresAt,
      },
      { remember: rememberSession.value },
    )
  }

  function clearLocalSession({ notice = '' } = {}) {
    sessionEpoch += 1
    refreshPromise = null
    accessToken.value = null
    refreshToken.value = null
    sessionId.value = null
    user.value = null
    rememberSession.value = false
    clearStoredSession()
    mode.value = 'login'
    authNotice.value = notice
  }

  async function refreshAccessToken() {
    if (!refreshToken.value) return null
    if (refreshPromise) return refreshPromise

    const currentRefreshToken = refreshToken.value
    const currentRemember = rememberSession.value
    const epochAtStart = sessionEpoch

    refreshPromise = (async () => {
      try {
        const response = await authApi.refresh(currentRefreshToken)
        if (epochAtStart !== sessionEpoch) return null
        applyTokenResponse(response.data, { remember: currentRemember })
        return response.data.access_token
      } catch {
        if (epochAtStart === sessionEpoch) {
          clearLocalSession({ notice: 'Your session expired. Please sign in again.' })
          syncUrl('/login')
        }
        return null
      } finally {
        refreshPromise = null
      }
    })()

    return refreshPromise
  }

  configureAuthHandlers({
    getAccessToken: () => accessToken.value,
    refreshAccessToken,
    onAuthFailure: () => {
      if (!accessToken.value && !refreshToken.value) return
      clearLocalSession({ notice: 'Your session expired. Please sign in again.' })
      syncUrl('/login')
    },
  })

  onScopeDispose(() => {
    sessionEpoch += 1
    refreshPromise = null
    resetAuthHandlers()
  })

  async function initializeAuth() {
    const stored = loadStoredSession()
    if (!stored) {
      isInitializing.value = false
      return
    }

    accessToken.value = stored.access_token
    refreshToken.value = stored.refresh_token
    sessionId.value = stored.session_id
    rememberSession.value = Boolean(stored.remember)
    isInitializing.value = true

    try {
      const response = await authApi.getCurrentUser()
      user.value = response.data.user
      sessionId.value = response.data.session_id || sessionId.value
      saveStoredSession(
        {
          access_token: accessToken.value,
          refresh_token: refreshToken.value,
          session_id: sessionId.value,
          user: user.value,
          expires_at: stored.expires_at,
        },
        { remember: rememberSession.value },
      )
      if (
        typeof window !== 'undefined' &&
        (window.location.pathname === '/login' || window.location.pathname === '/signup')
      ) {
        syncUrl('/')
      }
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        clearLocalSession({ notice: 'Your session expired. Please sign in again.' })
        syncUrl('/login')
      } else {
        clearLocalSession()
        authError.value = toSafeAuthError(error)
      }
    } finally {
      isInitializing.value = false
    }
  }

  async function signIn({ email, password, remember = false }) {
    isSubmitting.value = true
    authError.value = null
    authNotice.value = ''

    try {
      const response = await authApi.login({ email, password })
      applyTokenResponse(response.data, { remember })
      prefilledEmail.value = ''
      syncUrl('/')
    } catch (error) {
      authError.value = toSafeAuthError(error)
    } finally {
      isSubmitting.value = false
    }
  }

  async function signUp({ email, password, displayName = '', remember = false }) {
    isSubmitting.value = true
    authError.value = null
    authNotice.value = ''

    try {
      await authApi.register({ email, password, displayName })
    } catch (error) {
      authError.value = toSafeAuthError(error)
      isSubmitting.value = false
      return
    }

    try {
      const loginResponse = await authApi.login({ email, password })
      applyTokenResponse(loginResponse.data, { remember })
      prefilledEmail.value = ''
      syncUrl('/')
    } catch (loginError) {
      mode.value = 'login'
      prefilledEmail.value = email.trim()
      authNotice.value = 'Account created. Sign in with your new credentials.'
      authError.value = toSafeAuthError(loginError)
      syncUrl('/login')
    } finally {
      isSubmitting.value = false
    }
  }

  async function signOut() {
    const token = accessToken.value
    isSubmitting.value = true
    authError.value = null

    try {
      if (token) {
        await authApi.logout(token)
      }
    } catch {
      // Best-effort revocation; always clear local session regardless of server response.
    } finally {
      clearLocalSession()
      prefilledEmail.value = ''
      syncUrl('/login')
      isSubmitting.value = false
    }
  }

  function setMode(nextMode) {
    mode.value = nextMode === 'signup' ? 'signup' : 'login'
    authError.value = null
    authNotice.value = ''
    syncUrl(mode.value === 'signup' ? '/signup' : '/login')
  }

  function clearFeedback() {
    authError.value = null
    authNotice.value = ''
  }

  return {
    user,
    sessionId,
    isAuthenticated,
    isInitializing,
    isSubmitting,
    authError,
    authNotice,
    prefilledEmail,
    mode,
    displayLabel,
    initializeAuth,
    signIn,
    signUp,
    signOut,
    setMode,
    clearFeedback,
  }
}
