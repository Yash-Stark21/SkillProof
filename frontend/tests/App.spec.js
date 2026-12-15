import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../src/App.vue'
import * as scanApi from '../src/services/scanApi'
import { saveStoredSession } from '../src/services/tokenStorage'

const userProfile = {
  id: '11111111-1111-1111-1111-111111111111',
  email: 'alice@example.com',
  display_name: 'Alice',
  role: 'user',
  created_at: '2026-12-16T10:00:00Z',
}

const tokenPayload = {
  access_token: 'jwt-access-token',
  refresh_token: 'opaque-refresh-token',
  token_type: 'bearer',
  expires_in: 900,
  session_id: '22222222-2222-2222-2222-222222222222',
  user: userProfile,
}

const scanBase = {
  id: '9ec0aa44-ebac-471e-bbeb-82f34ef0fecd',
  repository: {
    provider: 'github',
    identity: 'github:octocat/example',
    owner: 'octocat',
    name: 'example',
    url: 'https://github.com/octocat/example',
  },
  commit_sha: null,
  detector_version: '0.1.0',
  coverage: null,
  error: null,
}

const completedScan = {
  ...scanBase,
  status: 'completed',
  phase: 'complete',
  commit_sha: '0123456789abcdef0123456789abcdef01234567',
  coverage: {
    state: 'complete',
    reasons: [],
    files_discovered: 8,
    files_inspected: 5,
    files_skipped_by_policy: 3,
  },
}

const evidenceItem = {
  id: 'evidence-1',
  contract_version: '0.1',
  canonical_skill_id: 'fastapi',
  rule_id: 'python.fastapi.route_decorator',
  detector_version: '0.1.0',
  repository: 'github:octocat/example',
  commit_sha: completedScan.commit_sha,
  path: 'app/main.py',
  content_hash: 'ef12e4c75a1dbc72c641ca357a9a983339b5557dc0fb14f17c58366e54231c0c',
  start_line: 12,
  end_line: 14,
  redacted_excerpt: '@app.get("/health")\nasync def health():\n    return {"status": "ok"}',
  evidence_kind: 'route',
  confidence: 'high',
  coverage_state: 'complete',
  claim_eligible: true,
}

const secondEvidenceItem = {
  ...evidenceItem,
  id: 'evidence-2',
  canonical_skill_id: 'pytest',
  rule_id: 'python.pytest.test_function',
  path: 'tests/test_main.py',
  start_line: 8,
  end_line: 11,
  redacted_excerpt: 'def test_health(client):\n    assert client.get("/health").status_code == 200',
  evidence_kind: 'test',
}

function mockResponse(body, { status = 200, retryAfter = null, requestId = 'req_test' } = {}) {
  const normalizedHeaders = {
    'retry-after': retryAfter,
    'x-request-id': requestId,
  }

  return {
    ok: status >= 200 && status < 300,
    status,
    headers: {
      get(name) {
        return normalizedHeaders[name.toLowerCase()] ?? null
      },
    },
    text: () => Promise.resolve(body === null ? '' : JSON.stringify(body)),
  }
}

async function mountAuthenticatedApp() {
  saveStoredSession({
    access_token: tokenPayload.access_token,
    refresh_token: tokenPayload.refresh_token,
    session_id: tokenPayload.session_id,
    user: userProfile,
    expires_at: Date.now() + 900_000,
  })
  globalThis.fetch.mockResolvedValueOnce(
    mockResponse({ user: userProfile, session_id: tokenPayload.session_id }),
  )

  const wrapper = mount(App)
  await flushPromises()
  return wrapper
}

describe('authentication gate and repository scan journey', () => {
  beforeEach(() => {
    vi.useFakeTimers()
    window.sessionStorage.clear()
    window.localStorage.clear()
    window.history.replaceState({}, '', '/')
    globalThis.fetch = vi.fn()
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.restoreAllMocks()
    window.sessionStorage.clear()
    window.localStorage.clear()
  })

  it('gates the repository scanner behind the login page when unauthenticated', async () => {
    const wrapper = mount(App)
    await flushPromises()

    expect(wrapper.find('[data-testid="auth-form"]').exists()).toBe(true)
    expect(wrapper.find('#repository-url').exists()).toBe(false)
    expect(wrapper.text()).toContain('Sign in to inspect')
    expect(globalThis.fetch).not.toHaveBeenCalled()
  })

  it('signs in, unlocks the scanner, and sends Bearer token on scan requests', async () => {
    globalThis.fetch.mockResolvedValueOnce(mockResponse(tokenPayload))

    const wrapper = mount(App)
    await flushPromises()

    await wrapper.find('#auth-email').setValue('alice@example.com')
    await wrapper.find('#auth-password').setValue('correct-horse-battery-staple')
    await wrapper.get('[data-testid="auth-form"]').trigger('submit')
    await flushPromises()

    expect(globalThis.fetch).toHaveBeenCalledTimes(1)
    expect(globalThis.fetch.mock.calls[0][0]).toBe('/api/v1/auth/login')
    expect(JSON.parse(globalThis.fetch.mock.calls[0][1].body)).toEqual({
      email: 'alice@example.com',
      password: 'correct-horse-battery-staple',
    })
    expect(wrapper.get('[data-testid="header-user"]').text()).toBe('Alice')
    expect(wrapper.find('#repository-url').exists()).toBe(true)
  })

  it('registers a new account without extra fields, then signs in automatically', async () => {
    globalThis.fetch
      .mockResolvedValueOnce(mockResponse(userProfile, { status: 201 }))
      .mockResolvedValueOnce(mockResponse(tokenPayload))

    const wrapper = mount(App)
    await flushPromises()

    await wrapper.get('[data-testid="auth-tab-signup"]').trigger('click')
    await wrapper.find('#auth-display-name').setValue('Alice')
    await wrapper.find('#auth-email').setValue('alice@example.com')
    await wrapper.find('#auth-password').setValue('correct-horse-battery-staple')
    await wrapper.find('#auth-confirm-password').setValue('correct-horse-battery-staple')
    await wrapper.get('[data-testid="auth-form"]').trigger('submit')
    await flushPromises()

    expect(globalThis.fetch).toHaveBeenCalledTimes(2)
    expect(globalThis.fetch.mock.calls[0][0]).toBe('/api/v1/auth/register')
    expect(JSON.parse(globalThis.fetch.mock.calls[0][1].body)).toEqual({
      email: 'alice@example.com',
      password: 'correct-horse-battery-staple',
      display_name: 'Alice',
    })
    expect(globalThis.fetch.mock.calls[1][0]).toBe('/api/v1/auth/login')
    expect(wrapper.find('#repository-url').exists()).toBe(true)
  })

  it('refreshes an expired access token once and retries the scan request', async () => {
    const wrapper = await mountAuthenticatedApp()

    const refreshedTokens = {
      ...tokenPayload,
      access_token: 'rotated-access-token',
      refresh_token: 'rotated-refresh-token',
      session_id: '33333333-3333-3333-3333-333333333333',
    }

    globalThis.fetch
      .mockResolvedValueOnce(
        mockResponse(
          {
            code: 'AUTH_INVALID_TOKEN',
            message: 'The access token is invalid or expired.',
            request_id: 'req_expired',
          },
          { status: 401 },
        ),
      )
      .mockResolvedValueOnce(mockResponse(refreshedTokens))
      .mockResolvedValueOnce(mockResponse(completedScan, { status: 202 }))
      .mockResolvedValueOnce(
        mockResponse({
          data: [evidenceItem],
          page: { next_cursor: null, limit: 100 },
          scan: { id: completedScan.id, status: 'completed', coverage: completedScan.coverage },
        }),
      )

    await wrapper.find('#repository-url').setValue('https://github.com/octocat/example')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(globalThis.fetch.mock.calls[2][0]).toBe('/api/v1/auth/refresh')
    expect(JSON.parse(globalThis.fetch.mock.calls[2][1].body)).toEqual({
      refresh_token: 'opaque-refresh-token',
    })
    expect(globalThis.fetch.mock.calls[3][0]).toBe('/api/v1/scans')
    expect(globalThis.fetch.mock.calls[3][1].headers.Authorization).toBe(
      'Bearer rotated-access-token',
    )
    expect(wrapper.text()).toContain('Complete coverage')
  })

  it('deduplicates concurrent 401 refreshes through a single refresh call', async () => {
    await mountAuthenticatedApp()

    const refreshedTokens = {
      ...tokenPayload,
      access_token: 'single-flight-access-token',
      refresh_token: 'single-flight-refresh-token',
    }

    globalThis.fetch.mockImplementation((url, options = {}) => {
      if (url === '/api/v1/auth/refresh') {
        return Promise.resolve(mockResponse(refreshedTokens))
      }
      if (options.headers?.Authorization === 'Bearer single-flight-access-token') {
        return Promise.resolve(mockResponse(completedScan))
      }
      return Promise.resolve(
        mockResponse(
          { code: 'AUTH_INVALID_TOKEN', message: 'Expired token.' },
          { status: 401 },
        ),
      )
    })

    const [first, second] = await Promise.all([
      scanApi.getScan(scanBase.id),
      scanApi.getScan(scanBase.id),
    ])

    expect(first.data.status).toBe('completed')
    expect(second.data.status).toBe('completed')
    const refreshCalls = globalThis.fetch.mock.calls.filter(
      ([url]) => url === '/api/v1/auth/refresh',
    )
    expect(refreshCalls).toHaveLength(1)
  })

  it('returns to login with notice and clears scan state when refresh fails', async () => {
    const wrapper = await mountAuthenticatedApp()

    await wrapper.get('[data-testid="demo-complete"]').trigger('click')
    expect(wrapper.text()).toContain('Complete coverage')

    globalThis.fetch
      .mockResolvedValueOnce(
        mockResponse(
          {
            code: 'AUTH_INVALID_TOKEN',
            message: 'The access token is invalid or expired.',
          },
          { status: 401 },
        ),
      )
      .mockResolvedValueOnce(
        mockResponse(
          {
            code: 'AUTH_SESSION_REVOKED',
            message: 'The session has been revoked. Please sign in again.',
          },
          { status: 401 },
        ),
      )

    await wrapper.find('#repository-url').setValue('https://github.com/octocat/example')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.find('[data-testid="auth-form"]').exists()).toBe(true)
    expect(wrapper.get('[data-testid="auth-notice"]').text()).toContain(
      'Your session expired. Please sign in again.',
    )
    expect(wrapper.find('#repository-url').exists()).toBe(false)
    expect(window.sessionStorage.length).toBe(0)
    expect(window.localStorage.length).toBe(0)
  })

  it('signs out cleanly, revokes the session, and clears active scan data', async () => {
    const wrapper = await mountAuthenticatedApp()
    await wrapper.get('[data-testid="demo-complete"]').trigger('click')
    expect(wrapper.text()).toContain('Complete coverage')

    globalThis.fetch.mockResolvedValueOnce(mockResponse(null, { status: 204 }))

    await wrapper.get('[data-testid="logout-button"]').trigger('click')
    await flushPromises()

    expect(globalThis.fetch.mock.calls[1][0]).toBe('/api/v1/auth/logout')
    expect(globalThis.fetch.mock.calls[1][1].headers.Authorization).toBe(
      'Bearer jwt-access-token',
    )
    expect(wrapper.find('[data-testid="auth-form"]').exists()).toBe(true)
    expect(wrapper.text()).not.toContain('Complete coverage')
  })

  it('submits once, honors Retry-After polling, and loads completed evidence', async () => {
    const wrapper = await mountAuthenticatedApp()

    globalThis.fetch
      .mockResolvedValueOnce(
        mockResponse({ ...scanBase, status: 'queued', phase: 'queued' }, { status: 202, retryAfter: '0' }),
      )
      .mockResolvedValueOnce(
        mockResponse(
          { ...scanBase, status: 'running', phase: 'detecting' },
          { retryAfter: '0' },
        ),
      )
      .mockResolvedValueOnce(mockResponse(completedScan))
      .mockResolvedValueOnce(
        mockResponse({
          data: [evidenceItem],
          page: { next_cursor: 'cursor-2', limit: 100 },
          scan: { id: completedScan.id, status: 'completed', coverage: completedScan.coverage },
        }),
      )
      .mockResolvedValueOnce(
        mockResponse({
          data: [secondEvidenceItem],
          page: { next_cursor: null, limit: 100 },
          scan: { id: completedScan.id, status: 'completed', coverage: completedScan.coverage },
        }),
      )

    await wrapper.find('#repository-url').setValue('https://github.com/octocat/example')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(globalThis.fetch).toHaveBeenCalledTimes(2)
    expect(wrapper.text()).toContain('Waiting for a scan slot')
    expect(wrapper.get('[data-testid="scan-submit"]').attributes('disabled')).toBeDefined()

    await vi.advanceTimersByTimeAsync(100)
    await flushPromises()
    expect(wrapper.text()).toContain('Detecting evidence with versioned rules')

    await vi.advanceTimersByTimeAsync(100)
    await flushPromises()

    expect(globalThis.fetch).toHaveBeenCalledTimes(6)
    expect(wrapper.text()).toContain('Complete coverage')
    expect(wrapper.text()).toContain('Fastapi')
    expect(wrapper.text()).toContain('2 findings')
    expect(wrapper.text()).toContain('Scan complete with 2 findings. Coverage: complete.')
    expect(wrapper.text()).toContain('app/main.py')
    expect(wrapper.get('[data-testid="evidence-excerpt"]').text()).toContain('@app.get')
    expect(globalThis.fetch.mock.calls[5][0]).toContain('cursor=cursor-2')

    const postOptions = globalThis.fetch.mock.calls[1][1]
    expect(postOptions.headers.Authorization).toBe('Bearer jwt-access-token')
    expect(JSON.parse(postOptions.body)).toEqual({
      repository_url: 'https://github.com/octocat/example',
    })
  })

  it('makes partial coverage unmistakable without asserting missing skills', async () => {
    const wrapper = await mountAuthenticatedApp()
    await wrapper.get('[data-testid="demo-partial"]').trigger('click')

    expect(wrapper.text()).toContain('Sample data')
    expect(wrapper.text()).toContain('Partial coverage')
    expect(wrapper.text()).toContain('Unobserved skills are not labeled missing')
    expect(wrapper.text()).toContain('file_count_limit_reached')
    expect(wrapper.text()).toContain('eligible_file_too_large')
    expect(globalThis.fetch).toHaveBeenCalledTimes(1)
  })

  it('shows only the safe API error and its request ID', async () => {
    const wrapper = await mountAuthenticatedApp()

    globalThis.fetch.mockResolvedValueOnce(
      mockResponse(
        {
          code: 'VALIDATION_ERROR',
          message: 'Only public github.com repository URLs are supported.',
          details: { internal_debug: 'must not be rendered' },
          request_id: 'req_01SAFE',
        },
        { status: 422 },
      ),
    )

    await wrapper.find('#repository-url').setValue('https://github.com/octocat/example')
    await wrapper.find('form').trigger('submit')
    await flushPromises()

    expect(wrapper.text()).toContain('Only public github.com repository URLs are supported.')
    expect(wrapper.text()).toContain('req_01SAFE')
    expect(wrapper.text()).not.toContain('must not be rendered')
  })

  it('re-enables retry when polling fails after a scan was queued', async () => {
    const wrapper = await mountAuthenticatedApp()

    globalThis.fetch
      .mockResolvedValueOnce(
        mockResponse(
          { ...scanBase, status: 'queued', phase: 'queued' },
          { status: 202, retryAfter: '0' },
        ),
      )
      .mockResolvedValueOnce(
        mockResponse(
          {
            code: 'NOT_READY',
            message: 'SkillProof is still getting ready. Try again shortly.',
            request_id: 'req_poll_retry',
          },
          { status: 503 },
        ),
      )
      .mockResolvedValueOnce(
        mockResponse(
          { ...scanBase, status: 'running', phase: 'detecting' },
          { retryAfter: '10' },
        ),
      )

    await wrapper.find('#repository-url').setValue('https://github.com/octocat/example')
    await wrapper.find('form').trigger('submit')
    await flushPromises()
    await vi.advanceTimersByTimeAsync(100)
    await flushPromises()

    expect(wrapper.text()).toContain('req_poll_retry')
    expect(wrapper.text()).toContain('Try again')
    expect(wrapper.get('[data-testid="scan-submit"]').attributes('disabled')).toBeUndefined()

    await wrapper.get('[data-testid="error-retry"]').trigger('click')
    await flushPromises()

    expect(globalThis.fetch).toHaveBeenCalledTimes(4)
    expect(globalThis.fetch.mock.calls[3][0]).toContain(`/scans/${scanBase.id}`)
    expect(globalThis.fetch.mock.calls[3][1]?.method).not.toBe('POST')
    expect(wrapper.text()).toContain('Detecting evidence with versioned rules')
  })
})
