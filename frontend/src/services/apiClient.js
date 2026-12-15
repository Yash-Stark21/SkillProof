const DEFAULT_RETRY_AFTER_MS = 2000
const MIN_RETRY_AFTER_MS = 100
const MAX_RETRY_AFTER_MS = 60000

const configuredBaseUrl = import.meta.env.VITE_API_BASE_URL || '/api/v1'
const API_BASE_URL = configuredBaseUrl.replace(/\/$/, '')

const FALLBACK_MESSAGES = {
  400: 'The request could not be understood. Check your input and try again.',
  401: 'Please sign in to continue.',
  403: 'You do not have permission to perform that action.',
  404: 'The requested resource could not be found.',
  409: 'The request conflicts with the current state.',
  422: 'Check the highlighted fields and try again.',
  429: 'Too many requests were made. Wait a moment and try again.',
  500: 'SkillProof could not complete the request.',
  503: 'SkillProof is not ready yet. Try again shortly.',
}

const DEFAULT_AUTH_HANDLERS = {
  getAccessToken: () => null,
  refreshAccessToken: async () => null,
  onAuthFailure: () => {},
}

let authHandlers = { ...DEFAULT_AUTH_HANDLERS }

export class ApiError extends Error {
  constructor({ code, message, requestId, status, fields = [], retryAfterMs = null }) {
    super(message)
    this.name = 'ApiError'
    this.code = code
    this.requestId = requestId
    this.status = status
    this.fields = Array.isArray(fields) ? fields : []
    this.retryAfterMs = retryAfterMs
  }
}

export function configureAuthHandlers(handlers = {}) {
  authHandlers = {
    ...DEFAULT_AUTH_HANDLERS,
    ...handlers,
  }
}

export function resetAuthHandlers() {
  authHandlers = { ...DEFAULT_AUTH_HANDLERS }
}

export function parseRetryAfter(value) {
  if (!value) return DEFAULT_RETRY_AFTER_MS

  const seconds = Number(value)
  let retryAfterMs

  if (Number.isFinite(seconds)) {
    retryAfterMs = seconds * 1000
  } else {
    const retryDate = Date.parse(value)
    retryAfterMs = Number.isNaN(retryDate) ? DEFAULT_RETRY_AFTER_MS : retryDate - Date.now()
  }

  return Math.min(Math.max(retryAfterMs, MIN_RETRY_AFTER_MS), MAX_RETRY_AFTER_MS)
}

function extractFieldErrors(details) {
  if (!Array.isArray(details?.fields)) return []

  return details.fields
    .filter(
      (item) =>
        item &&
        typeof item === 'object' &&
        typeof item.field === 'string' &&
        typeof item.message === 'string',
    )
    .map((item) => ({
      field: item.field,
      message: item.message,
    }))
}

async function parseBody(response) {
  const text = await response.text()
  if (!text) return null

  try {
    return JSON.parse(text)
  } catch {
    return null
  }
}

function hasAuthorizationHeader(headers) {
  if (!headers) return false
  return Object.keys(headers).some((key) => key.toLowerCase() === 'authorization')
}

export async function request(path, options = {}) {
  const { auth = 'optional', _retried = false, headers: customHeaders = {}, ...fetchOptions } = options

  const headers = {
    Accept: 'application/json',
    ...(fetchOptions.body ? { 'Content-Type': 'application/json' } : {}),
    ...customHeaders,
  }

  if (auth !== 'none' && !hasAuthorizationHeader(headers)) {
    const token = authHandlers.getAccessToken()
    if (token) {
      headers.Authorization = `Bearer ${token}`
    }
  }

  let response

  try {
    response = await fetch(`${API_BASE_URL}${path}`, {
      ...fetchOptions,
      headers,
    })
  } catch {
    throw new ApiError({
      code: 'NETWORK_ERROR',
      message: 'We could not reach SkillProof. Check your connection and try again.',
      requestId: null,
      status: 0,
    })
  }

  const body = await parseBody(response)
  const requestId = body?.request_id || response.headers.get('X-Request-ID') || null
  const retryAfterHeader = response.headers.get('Retry-After')

  if (!response.ok) {
    const apiError = new ApiError({
      code: typeof body?.code === 'string' ? body.code : 'REQUEST_FAILED',
      message:
        typeof body?.message === 'string'
          ? body.message
          : FALLBACK_MESSAGES[response.status] || 'The request could not be completed.',
      requestId,
      status: response.status,
      fields: extractFieldErrors(body?.details),
      retryAfterMs: retryAfterHeader ? parseRetryAfter(retryAfterHeader) : null,
    })

    if (
      response.status === 401 &&
      auth !== 'none' &&
      !_retried &&
      apiError.code !== 'INVALID_CREDENTIALS'
    ) {
      const nextToken = await authHandlers.refreshAccessToken()
      if (nextToken) {
        return request(path, {
          ...options,
          _retried: true,
          headers: {
            ...customHeaders,
            Authorization: `Bearer ${nextToken}`,
          },
        })
      }
      authHandlers.onAuthFailure(apiError)
    }

    throw apiError
  }

  return {
    data: body,
    requestId,
    retryAfterMs: parseRetryAfter(retryAfterHeader),
  }
}
