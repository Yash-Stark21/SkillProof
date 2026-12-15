import { fileURLToPath } from 'node:url'
import { expect, test } from '@playwright/test'
import vue from '@vitejs/plugin-vue'
import { createServer } from 'vite'

const REPOSITORY_URL = 'https://github.com/skillproof-fixtures/positive-fastapi'
const COMMIT_SHA = '1111111111111111111111111111111111111111'
const CONTENT_HASH = '495e2ce4a7f9220ec46f83ed55a1d87c81fb6107a3c2ea41abef900296d1bc96'
const FRONTEND_ROOT = fileURLToPath(new URL('..', import.meta.url))

let viteServer

test.beforeAll(async () => {
  viteServer = await createServer({
    configFile: false,
    root: FRONTEND_ROOT,
    clearScreen: false,
    logLevel: 'error',
    plugins: [vue()],
    server: {
      host: '127.0.0.1',
      port: 5173,
      strictPort: true,
      proxy: {
        '/api': {
          target: 'http://127.0.0.1:8000',
          changeOrigin: true,
        },
      },
    },
  })
  await viteServer.listen()
})

test.afterAll(async () => {
  await viteServer?.close()
})

test('completes a repository scan and exposes exact persisted provenance', async ({
  page,
  request,
}) => {
  const readiness = await request.get('/api/v1/health/ready')
  expect(readiness.ok()).toBe(true)
  expect(await readiness.json()).toMatchObject({
    status: 'ready',
    checks: { database: 'ok' },
  })

  const pageErrors = []
  page.on('pageerror', (error) => pageErrors.push(error.message))

  await page.goto('/')
  await expect(page.getByRole('heading', { name: 'Sign in to SkillProof' })).toBeVisible()

  const testEmail = `e2e-${Date.now()}@example.com`
  await page.getByTestId('auth-tab-signup').click()
  await page.getByLabel('Display name (optional)').fill('E2E Reviewer')
  await page.getByLabel('Email address').fill(testEmail)
  await page.getByLabel('Password', { exact: true }).fill('correct-horse-battery-staple')
  await page.getByLabel('Confirm password', { exact: true }).fill('correct-horse-battery-staple')
  await page.getByTestId('auth-submit').click()

  await expect(page.getByRole('heading', { name: 'Inspect your public work' })).toBeVisible()

  const createScanResponse = page.waitForResponse(
    (response) =>
      new URL(response.url()).pathname === '/api/v1/scans' &&
      response.request().method() === 'POST',
  )

  await page.getByLabel('Public GitHub repository URL').fill(REPOSITORY_URL)
  await page.getByTestId('scan-submit').click()

  const createResponse = await createScanResponse
  expect(createResponse.status()).toBe(202)
  expect(createResponse.request().postDataJSON()).toEqual({ repository_url: REPOSITORY_URL })

  await expect(
    page.getByRole('heading', { name: 'skillproof-fixtures/positive-fastapi' }),
  ).toBeVisible()
  await expect(page.getByRole('region', { name: 'Complete coverage' })).toBeVisible({
    timeout: 30_000,
  })
  await expect(page.getByRole('heading', { name: '7 findings' })).toBeVisible()
  await expect(page.getByText('Scan complete with 7 findings. Coverage: complete.')).toBeAttached()

  const manifestEvidence = page
    .getByRole('button')
    .filter({ hasText: 'Fastapi' })
    .filter({ hasText: 'pyproject.toml' })
  await expect(manifestEvidence).toHaveCount(1)
  await manifestEvidence.click()

  const evidenceDetail = page.getByRole('article', { name: 'Fastapi' })
  await expect(evidenceDetail).toContainText('pyproject.toml')
  await expect(evidenceDetail).toContainText('Line 5')
  await expect(evidenceDetail.getByTestId('evidence-excerpt')).toHaveText(
    '  "fastapi==0.115.0",',
  )

  await evidenceDetail.getByText('View provenance').click()
  await expect(evidenceDetail.getByText('fastapi.manifest_dependency', { exact: true })).toBeVisible()
  await expect(evidenceDetail.getByText(COMMIT_SHA, { exact: true })).toBeVisible()
  await expect(evidenceDetail.getByText(CONTENT_HASH, { exact: true })).toBeVisible()
  await expect(evidenceDetail.getByText('0.1.0', { exact: true })).toBeVisible()

  await page.getByTestId('logout-button').click()
  await expect(page.getByRole('heading', { name: 'Sign in to SkillProof' })).toBeVisible()
  expect(pageErrors).toEqual([])
})
