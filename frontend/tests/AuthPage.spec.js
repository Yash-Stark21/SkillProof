import { mount } from '@vue/test-utils'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import AuthPage from '../src/components/AuthPage.vue'
import {
  AUTH_STORAGE_KEY,
  clearStoredSession,
  loadStoredSession,
  saveStoredSession,
} from '../src/services/tokenStorage'

describe('tokenStorage', () => {
  beforeEach(() => {
    window.sessionStorage.clear()
    window.localStorage.clear()
  })

  afterEach(() => {
    window.sessionStorage.clear()
    window.localStorage.clear()
  })

  it('stores in sessionStorage by default and localStorage when remember is true', () => {
    saveStoredSession(
      {
        access_token: 'acc-1',
        refresh_token: 'ref-1',
        session_id: 'sid-1',
        user: { email: 'alice@example.com' },
      },
      { remember: false },
    )

    expect(window.sessionStorage.getItem(AUTH_STORAGE_KEY)).not.toBeNull()
    expect(window.localStorage.getItem(AUTH_STORAGE_KEY)).toBeNull()
    expect(loadStoredSession()?.remember).toBe(false)

    saveStoredSession(
      {
        access_token: 'acc-2',
        refresh_token: 'ref-2',
        session_id: 'sid-2',
        user: { email: 'alice@example.com' },
      },
      { remember: true },
    )

    expect(window.sessionStorage.getItem(AUTH_STORAGE_KEY)).toBeNull()
    expect(window.localStorage.getItem(AUTH_STORAGE_KEY)).not.toBeNull()
    expect(loadStoredSession()?.remember).toBe(true)

    clearStoredSession()
    expect(loadStoredSession()).toBeNull()
  })
})

describe('AuthPage', () => {
  it('validates login fields and emits trimmed credentials', async () => {
    const wrapper = mount(AuthPage, {
      props: { mode: 'login' },
    })

    await wrapper.get('[data-testid="auth-form"]').trigger('submit')
    expect(wrapper.text()).toContain('Enter a valid email address.')
    expect(wrapper.text()).toContain('Enter your password.')
    expect(wrapper.emitted('submit-login')).toBeUndefined()

    await wrapper.find('#auth-email').setValue('  alice@example.com  ')
    await wrapper.find('#auth-password').setValue('correct-horse-battery-staple')
    await wrapper.get('[data-testid="auth-remember"]').setValue(true)
    await wrapper.get('[data-testid="auth-form"]').trigger('submit')

    expect(wrapper.emitted('submit-login')).toEqual([
      [
        {
          email: 'alice@example.com',
          password: 'correct-horse-battery-staple',
          remember: true,
        },
      ],
    ])
  })

  it('validates 12-char password and matching confirmation in signup mode', async () => {
    const wrapper = mount(AuthPage, {
      props: { mode: 'signup' },
    })

    await wrapper.find('#auth-display-name').setValue('  Alice  ')
    await wrapper.find('#auth-email').setValue('alice@example.com')
    await wrapper.find('#auth-password').setValue('short-pw')
    await wrapper.find('#auth-confirm-password').setValue('different')
    await wrapper.get('[data-testid="auth-form"]').trigger('submit')

    expect(wrapper.text()).toContain(
      'Password must be between 12 and 128 characters and cannot be blank.',
    )
    expect(wrapper.text()).toContain('Passwords must match.')
    expect(wrapper.emitted('submit-signup')).toBeUndefined()

    await wrapper.find('#auth-password').setValue('correct-horse-battery-staple')
    await wrapper.find('#auth-confirm-password').setValue('correct-horse-battery-staple')
    await wrapper.get('[data-testid="auth-form"]').trigger('submit')

    expect(wrapper.emitted('submit-signup')).toEqual([
      [
        {
          email: 'alice@example.com',
          password: 'correct-horse-battery-staple',
          displayName: 'Alice',
          remember: false,
        },
      ],
    ])
  })

  it('toggles password visibility with accessible state', async () => {
    const wrapper = mount(AuthPage, {
      props: { mode: 'login' },
    })

    const input = wrapper.find('#auth-password')
    const toggle = wrapper.get('[data-testid="toggle-password"]')

    expect(input.attributes('type')).toBe('password')
    expect(toggle.attributes('aria-pressed')).toBe('false')

    await toggle.trigger('click')
    expect(input.attributes('type')).toBe('text')
    expect(toggle.attributes('aria-pressed')).toBe('true')
  })

  it('renders safe server errors, field messages, retry hints, and notices', () => {
    const wrapper = mount(AuthPage, {
      props: {
        mode: 'signup',
        notice: 'Your session expired. Please sign in again.',
        error: {
          code: 'RATE_LIMITED',
          message: 'Too many authentication attempts. Wait a moment and try again.',
          request_id: 'req_auth_429',
          retry_after_seconds: 30,
          fields: [{ field: 'email', message: 'Enter a valid email address.' }],
        },
      },
    })

    expect(wrapper.get('[data-testid="auth-notice"]').text()).toContain(
      'Your session expired. Please sign in again.',
    )
    const alertText = wrapper.get('[data-testid="auth-error"]').text()
    expect(alertText).toContain('RATE_LIMITED')
    expect(alertText).toContain('Too many authentication attempts.')
    expect(alertText).toContain('Try again in about 30s.')
    expect(alertText).toContain('req_auth_429')
    expect(wrapper.find('#auth-email-error').text()).toBe('Enter a valid email address.')
  })
})
