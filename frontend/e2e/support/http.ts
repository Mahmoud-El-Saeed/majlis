import type { Page, Route } from '@playwright/test'

// Shared fake-API plumbing: every mocked e2e spec answers JSON with CORS
// headers, so the shape lives here once instead of per spec.
export const CORS_HEADERS = {
  'Access-Control-Allow-Origin': '*',
  'Access-Control-Allow-Headers': 'content-type, authorization',
  'Access-Control-Allow-Methods': 'GET, POST, PUT, PATCH, DELETE, OPTIONS',
}

export function json(route: Route, body: unknown, status = 200): Promise<void> {
  return route.fulfill({
    status,
    contentType: 'application/json',
    headers: { ...CORS_HEADERS },
    body: JSON.stringify(body),
  })
}

// Anonymous API: every call 401s (the /auth/me probe every page makes on
// load) — for specs that only render signed-out surfaces.
export async function installAnonApi(page: Page): Promise<void> {
  await page.route('**/api/v1/**', async (route) => {
    if (route.request().method() === 'OPTIONS') return json(route, null, 204)
    return json(route, { detail: 'Unauthorized' }, 401)
  })
}
