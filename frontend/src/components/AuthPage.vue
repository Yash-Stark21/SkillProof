<script setup>
import { computed, ref, watch } from 'vue'

const EMAIL_PATTERN = /^[^@\s]+@[^@\s]+\.[^@\s]+$/
const MIN_PASSWORD_LENGTH = 12
const MAX_PASSWORD_LENGTH = 128
const MAX_DISPLAY_NAME_LENGTH = 120

const props = defineProps({
  mode: {
    type: String,
    default: 'login',
  },
  busy: {
    type: Boolean,
    default: false,
  },
  error: {
    type: Object,
    default: null,
  },
  notice: {
    type: String,
    default: '',
  },
  prefilledEmail: {
    type: String,
    default: '',
  },
})

const emit = defineEmits(['update:mode', 'submit-login', 'submit-signup', 'clear-feedback'])

const email = ref(props.prefilledEmail || '')
const password = ref('')
const confirmPassword = ref('')
const displayName = ref('')
const remember = ref(false)
const showPassword = ref(false)
const showConfirmPassword = ref(false)
const localFieldErrors = ref({})

const isSignup = computed(() => props.mode === 'signup')
const passwordLengthOk = computed(
  () =>
    password.value.length >= MIN_PASSWORD_LENGTH &&
    password.value.length <= MAX_PASSWORD_LENGTH &&
    password.value.trim().length > 0,
)

const fieldErrors = computed(() => {
  const merged = { ...localFieldErrors.value }
  if (Array.isArray(props.error?.fields)) {
    for (const item of props.error.fields) {
      if (item?.field && item?.message && !merged[item.field]) {
        merged[item.field] = item.message
      }
    }
  }
  return merged
})

watch(
  () => props.prefilledEmail,
  (nextEmail) => {
    if (nextEmail) {
      email.value = nextEmail
    }
  },
)

watch(
  () => props.mode,
  () => {
    localFieldErrors.value = {}
    password.value = ''
    confirmPassword.value = ''
    showPassword.value = false
    showConfirmPassword.value = false
  },
)

function clearFieldError(field) {
  if (localFieldErrors.value[field]) {
    const next = { ...localFieldErrors.value }
    delete next[field]
    localFieldErrors.value = next
  }
  if (props.error || props.notice) {
    emit('clear-feedback')
  }
}

function switchMode(nextMode) {
  if (props.busy || nextMode === props.mode) return
  emit('update:mode', nextMode)
}

function validateForm() {
  const nextErrors = {}
  const trimmedEmail = email.value.trim()
  const trimmedName = displayName.value.trim()

  if (!trimmedEmail || trimmedEmail.length < 5 || trimmedEmail.length > 320 || !EMAIL_PATTERN.test(trimmedEmail)) {
    nextErrors.email = 'Enter a valid email address.'
  }

  if (isSignup.value) {
    if (trimmedName.length > MAX_DISPLAY_NAME_LENGTH) {
      nextErrors.display_name = 'Display name cannot exceed 120 characters.'
    }

    if (
      password.value.length < MIN_PASSWORD_LENGTH ||
      password.value.length > MAX_PASSWORD_LENGTH ||
      !password.value.trim()
    ) {
      nextErrors.password =
        'Password must be between 12 and 128 characters and cannot be blank.'
    }

    if (!confirmPassword.value || confirmPassword.value !== password.value) {
      nextErrors.confirm_password = 'Passwords must match.'
    }
  } else if (!password.value) {
    nextErrors.password = 'Enter your password.'
  }

  localFieldErrors.value = nextErrors
  return Object.keys(nextErrors).length === 0
}

function handleSubmit() {
  if (props.busy) return
  emit('clear-feedback')

  if (!validateForm()) return

  if (isSignup.value) {
    emit('submit-signup', {
      email: email.value.trim(),
      password: password.value,
      displayName: displayName.value.trim(),
      remember: remember.value,
    })
    return
  }

  emit('submit-login', {
    email: email.value.trim(),
    password: password.value,
    remember: remember.value,
  })
}
</script>

<template>
  <section class="auth-hero" aria-labelledby="auth-hero-title">
    <div class="hero-grid page-shell auth-grid">
      <div class="hero-copy">
        <p class="eyebrow"><span aria-hidden="true"></span> Evidence-first workspace</p>
        <h1 v-if="isSignup" id="auth-hero-title">
          Create your account to <em>build inspectable proof.</em>
        </h1>
        <h1 v-else id="auth-hero-title">
          Sign in to inspect <em>evidence you can verify.</em>
        </h1>
        <p class="hero-intro">
          Access your SkillProof workspace to run owner-scoped repository scans, review
          commit-pinned findings, and keep evidence traceable across sessions.
        </p>
        <ul class="hero-points" aria-label="Workspace safeguards">
          <li><span aria-hidden="true">✓</span> Owner-scoped scans &amp; reports</li>
          <li><span aria-hidden="true">✓</span> Short-lived tokens with rotating sessions</li>
          <li><span aria-hidden="true">✓</span> Read-only repository inspection</li>
        </ul>
      </div>

      <div class="scan-card auth-card">
        <div class="auth-tabs" role="tablist" aria-label="Authentication mode">
          <button
            type="button"
            role="tab"
            class="auth-tab"
            :class="{ 'is-active': !isSignup }"
            :aria-selected="!isSignup"
            :disabled="busy"
            data-testid="auth-tab-login"
            @click="switchMode('login')"
          >
            Sign in
          </button>
          <button
            type="button"
            role="tab"
            class="auth-tab"
            :class="{ 'is-active': isSignup }"
            :aria-selected="isSignup"
            :disabled="busy"
            data-testid="auth-tab-signup"
            @click="switchMode('signup')"
          >
            Create account
          </button>
        </div>

        <div class="scan-card__heading">
          <div>
            <p class="micro-label">
              {{ isSignup ? 'New workspace account' : 'Existing account' }}
            </p>
            <h2>{{ isSignup ? 'Create your account' : 'Sign in to SkillProof' }}</h2>
          </div>
          <span class="provider-pill"><span aria-hidden="true">●</span> Session auth</span>
        </div>

        <div
          v-if="notice"
          class="auth-notice"
          role="status"
          data-testid="auth-notice"
        >
          {{ notice }}
        </div>

        <div
          v-if="error"
          class="auth-error"
          role="alert"
          data-testid="auth-error"
        >
          <p class="micro-label">{{ error.code || 'AUTH_ERROR' }}</p>
          <p class="auth-error__message">{{ error.message }}</p>
          <p v-if="error.retry_after_seconds" class="auth-error__meta">
            Try again in about {{ error.retry_after_seconds }}s.
          </p>
          <p v-if="error.request_id" class="request-id">
            Request ID: <code>{{ error.request_id }}</code>
          </p>
        </div>

        <form
          class="auth-form"
          data-testid="auth-form"
          novalidate
          @submit.prevent="handleSubmit"
        >
          <div v-if="isSignup" class="auth-field">
            <label for="auth-display-name">Display name (optional)</label>
            <input
              id="auth-display-name"
              v-model="displayName"
              type="text"
              autocomplete="name"
              maxlength="120"
              placeholder="Ada Lovelace"
              class="auth-input"
              :aria-invalid="Boolean(fieldErrors.display_name)"
              :aria-describedby="fieldErrors.display_name ? 'auth-display-name-error' : undefined"
              :disabled="busy"
              @input="clearFieldError('display_name')"
            />
            <p
              v-if="fieldErrors.display_name"
              id="auth-display-name-error"
              class="field-error"
              role="alert"
            >
              {{ fieldErrors.display_name }}
            </p>
          </div>

          <div class="auth-field">
            <label for="auth-email">Email address</label>
            <input
              id="auth-email"
              v-model="email"
              type="email"
              inputmode="email"
              autocomplete="email"
              placeholder="you@example.com"
              class="auth-input"
              :aria-invalid="Boolean(fieldErrors.email)"
              :aria-describedby="fieldErrors.email ? 'auth-email-error' : undefined"
              :disabled="busy"
              required
              @input="clearFieldError('email')"
            />
            <p
              v-if="fieldErrors.email"
              id="auth-email-error"
              class="field-error"
              role="alert"
            >
              {{ fieldErrors.email }}
            </p>
          </div>

          <div class="auth-field">
            <label for="auth-password">Password</label>
            <div class="password-input-wrap">
              <input
                id="auth-password"
                v-model="password"
                :type="showPassword ? 'text' : 'password'"
                :autocomplete="isSignup ? 'new-password' : 'current-password'"
                :placeholder="isSignup ? 'Minimum 12 characters' : 'Enter your password'"
                class="auth-input auth-input--password"
                :aria-invalid="Boolean(fieldErrors.password)"
                :aria-describedby="
                  fieldErrors.password
                    ? 'auth-password-error'
                    : isSignup
                      ? 'auth-password-hint'
                      : undefined
                "
                :disabled="busy"
                required
                @input="clearFieldError('password')"
              />
              <button
                type="button"
                class="password-toggle"
                :aria-pressed="showPassword"
                :aria-label="showPassword ? 'Hide password' : 'Show password'"
                :disabled="busy"
                data-testid="toggle-password"
                @click="showPassword = !showPassword"
              >
                {{ showPassword ? 'Hide' : 'Show' }}
              </button>
            </div>
            <p
              v-if="isSignup"
              id="auth-password-hint"
              class="password-hint"
              :class="{ 'is-valid': passwordLengthOk }"
            >
              At least 12 characters ({{ password.length }}/12). Passphrases work great.
            </p>
            <p
              v-if="fieldErrors.password"
              id="auth-password-error"
              class="field-error"
              role="alert"
            >
              {{ fieldErrors.password }}
            </p>
          </div>

          <div v-if="isSignup" class="auth-field">
            <label for="auth-confirm-password">Confirm password</label>
            <div class="password-input-wrap">
              <input
                id="auth-confirm-password"
                v-model="confirmPassword"
                :type="showConfirmPassword ? 'text' : 'password'"
                autocomplete="new-password"
                placeholder="Re-enter your password"
                class="auth-input auth-input--password"
                :aria-invalid="Boolean(fieldErrors.confirm_password)"
                :aria-describedby="
                  fieldErrors.confirm_password ? 'auth-confirm-password-error' : undefined
                "
                :disabled="busy"
                required
                @input="clearFieldError('confirm_password')"
              />
              <button
                type="button"
                class="password-toggle"
                :aria-pressed="showConfirmPassword"
                :aria-label="showConfirmPassword ? 'Hide confirm password' : 'Show confirm password'"
                :disabled="busy"
                data-testid="toggle-confirm-password"
                @click="showConfirmPassword = !showConfirmPassword"
              >
                {{ showConfirmPassword ? 'Hide' : 'Show' }}
              </button>
            </div>
            <p
              v-if="fieldErrors.confirm_password"
              id="auth-confirm-password-error"
              class="field-error"
              role="alert"
            >
              {{ fieldErrors.confirm_password }}
            </p>
          </div>

          <label class="auth-checkbox" for="auth-remember">
            <input
              id="auth-remember"
              v-model="remember"
              type="checkbox"
              :disabled="busy"
              data-testid="auth-remember"
            />
            <span>Keep me signed in on this device</span>
          </label>

          <button
            class="button button--primary auth-submit"
            type="submit"
            :disabled="busy"
            data-testid="auth-submit"
          >
            <span v-if="busy" class="button-spinner" aria-hidden="true"></span>
            <template v-if="busy">
              {{ isSignup ? 'Creating account…' : 'Signing in…' }}
            </template>
            <template v-else>
              {{ isSignup ? 'Create account' : 'Sign in' }}
            </template>
          </button>
        </form>

        <div class="auth-switch">
          <template v-if="isSignup">
            <span>Already have an account?</span>
            <button
              type="button"
              class="text-button"
              :disabled="busy"
              data-testid="switch-to-login"
              @click="switchMode('login')"
            >
              Sign in
            </button>
          </template>
          <template v-else>
            <span>New to SkillProof?</span>
            <button
              type="button"
              class="text-button"
              :disabled="busy"
              data-testid="switch-to-signup"
              @click="switchMode('signup')"
            >
              Create an account
            </button>
          </template>
        </div>
      </div>
    </div>
    <div class="hero-grid-pattern" aria-hidden="true"></div>
  </section>
</template>
