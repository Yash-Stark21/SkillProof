import { ApiError, request } from './apiClient'

export { ApiError }

export function startScan(repositoryUrl) {
  return request('/scans', {
    method: 'POST',
    body: JSON.stringify({ repository_url: repositoryUrl }),
  })
}

export function getScan(scanId) {
  return request(`/scans/${encodeURIComponent(scanId)}`)
}

export function getEvidence(scanId, cursor = null) {
  const query = new URLSearchParams({ limit: '100' })
  if (cursor) query.set('cursor', cursor)

  return request(`/scans/${encodeURIComponent(scanId)}/evidence?${query.toString()}`)
}
