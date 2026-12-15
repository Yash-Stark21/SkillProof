import { request } from './apiClient'

export function register({ email, password, displayName }) {
  const payload = {
    email: email.trim(),
    password,
  }

  if (typeof displayName === 'string' && displayName.trim().length > 0) {
    payload.display_name = displayName.trim()
  }

  return request('/auth/register', {
    method: 'POST',
    auth: 'none',
    body: JSON.stringify(payload),
  })
}

export function login({ email, password }) {
  return request('/auth/login', {
    method: 'POST',
    auth: 'none',
    body: JSON.stringify({
      email: email.trim(),
      password,
    }),
  })
}

export function refresh(refreshToken) {
  return request('/auth/refresh', {
    method: 'POST',
    auth: 'none',
    body: JSON.stringify({
      refresh_token: refreshToken,
    }),
  })
}

export function getCurrentUser(accessToken = null) {
  return request('/auth/me', {
    auth: 'required',
    headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
  })
}

export function logout(accessToken = null) {
  return request('/auth/logout', {
    method: 'POST',
    auth: 'none',
    headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
  })
}

export function logoutAll(accessToken = null) {
  return request('/auth/logout-all', {
    method: 'POST',
    auth: 'none',
    headers: accessToken ? { Authorization: `Bearer ${accessToken}` } : {},
  })
}
