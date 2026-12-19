import { expect, test, Page } from '@playwright/test';

/** Wait until at least one scenario has results (a fresh stack seeds and simulates first). */
async function waitForResults(page: Page): Promise<void> {
  await expect.poll(async () => (await (await page.request.get('/api/scenarios')).json()).length, { timeout: 15 * 60_000, intervals: [5000] }).toBeGreaterThan(0);
}

test.describe('Suriname simulation app', () => {
  test.beforeAll(async ({ browser }) => {
    test.setTimeout(16 * 60_000);
    const page = await browser.newPage();
    await waitForResults(page);
    await page.close();
  });

  test('API serves borders and vector tiles', async ({ request }) => {
    const resorts = await (await request.get('/api/geo/resorts')).json();
    expect(resorts.features.length).toBeGreaterThan(60);
    const tile = await request.get('/api/tiles/households/10/354/495.pbf'); // Paramaribo
    expect(tile.ok()).toBeTruthy();
    expect((await tile.body()).length).toBeGreaterThan(1000);
  });

  test('map loads with resorts coloured and live updates connected', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByTestId('map')).toHaveAttribute('data-ready', 'true');
    await expect(page.getByTestId('live')).toHaveText('Live');
    const n = await page.evaluate(() => {
      const map = (window as unknown as { __map: { querySourceFeatures: (s: string) => unknown[] } }).__map;
      return map.querySourceFeatures('resorts').length;
    });
    expect(n).toBeGreaterThan(0);
    await expect(page.getByTestId('area-title')).toHaveText('Suriname');
    await expect(page.getByTestId('area-value')).toContainText('SRD');
    await expect(page.getByTestId('ranking').locator('li')).toHaveCount(61);
  });

  test('changing the metric updates the panel', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByTestId('area-value')).toContainText('SRD');
    await page.getByTestId('metric').selectOption('poverty_pct');
    await expect(page.getByTestId('area-value')).toContainText('%');
  });

  test('time bar moves through the years', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByTestId('year')).toHaveText('2026');
    const slider = page.getByTestId('year-slider');
    await expect.poll(async () => Number(await slider.getAttribute('max'))).toBeGreaterThan(0);
    await slider.fill('1');
    await expect(page.getByTestId('year')).toHaveText('2027');
    await page.getByTestId('play').click();
    await expect(page.getByTestId('year')).not.toHaveText('2027', { timeout: 5000 });
    await page.getByTestId('play').click();
  });

  test('clicking a resort in the ranking selects it', async ({ page }) => {
    await page.goto('/');
    const first = page.getByTestId('ranking').locator('li button').first();
    const name = (await first.textContent())!.trim().split(' ')[0];
    await first.click();
    await expect(page.getByTestId('area-title')).toContainText(name);
  });

  test('a new run shows up and reports progress live', async ({ page }) => {
    test.setTimeout(10 * 60_000);
    await page.goto('/');
    await expect(page.getByTestId('live')).toHaveText('Live');
    const before = await (await page.request.get('/api/runs')).json();
    const res = await page.request.post('/api/runs', { data: { scenario: 'no_oil', hours: 'off', years: '2027-2027' } });
    expect(res.status()).toBe(201);
    const run = await res.json();
    expect(run.id).toBeGreaterThan(Math.max(0, ...before.map((r: { id: number }) => r.id)));
    const item = page.getByTestId('run-list').locator('li', { hasText: `#${run.id} ` });
    await expect(item).toBeVisible(); // arrives through the live event, no reload
    await expect(item).toHaveAttribute('data-status', 'done', { timeout: 9 * 60_000 });
  });
});
