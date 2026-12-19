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

  test('one timeline in real time: dates and hours in order', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByTestId('year')).toHaveText('2026');
    const slider = page.getByTestId('timeline');   // every hour of the run's years
    await expect.poll(async () => Number(await slider.getAttribute('max'))).toBeGreaterThan(8760);
    await slider.fill(String(8760 + 20));          // Fri 1 Jan 2027, 20:00
    await expect(page.getByTestId('year')).toHaveText('2027');
    await expect(page.getByTestId('time-label')).toContainText('Fri 1 Jan 2027');
    await page.getByTestId('play').click();
    await expect(page.getByTestId('time-label')).not.toContainText('Fri 1 Jan 2027 · 20:00', { timeout: 10000 });
    await page.getByTestId('play').click();
  });

  test('clicking a resort in the ranking selects it', async ({ page }) => {
    await page.goto('/');
    const first = page.getByTestId('ranking').locator('li button').first();
    const name = (await first.textContent())!.trim().split(' ')[0];
    await first.click();
    await expect(page.getByTestId('area-title')).toContainText(name);
  });

  test('traffic: moving cars, mopeds and people, and houses when zoomed in', async ({ page }) => {
    test.setTimeout(180_000);
    await page.goto('/');
    await expect(page.getByTestId('map')).toHaveAttribute('data-ready', 'true');
    await page.getByTestId('gpu').uncheck();      // the map's own sampled cars (the GPU layer has its own test)
    await expect(page.getByTestId('traffic-stats')).toContainText('car');
    // by default cars start at homes of households with a car (on a fresh database the first trips wait for the
    // traffic of the year to be computed)
    await expect(page.getByTestId('trips-hour')).toBeVisible({ timeout: 90_000 });
    await page.getByTestId('car-mode').selectOption('roads');
    await expect(page.getByTestId('traffic-stats')).toContainText('cars');
    await page.getByTestId('car-mode').selectOption('homes');
    type M = { querySourceFeatures: (s: string) => { geometry: { coordinates: number[] } }[]; getLayoutProperty: (l: string, p: string) => string; jumpTo: (o: object) => void };
    const first = () => page.evaluate(() => {
      const m = (window as unknown as { __map: M }).__map;
      return m.querySourceFeatures('vehicles').slice(0, 20).map((f) => f.geometry.coordinates.join(','));
    });
    await expect.poll(async () => (await first()).length).toBeGreaterThan(0);
    const a = await first();
    await page.waitForTimeout(1500);
    expect(await first()).not.toEqual(a); // the dots move
    await page.getByTestId('vehicles').uncheck();
    await expect(page.getByTestId('traffic-stats')).toHaveCount(0);
    await page.evaluate(() => (window as unknown as { __map: M }).__map.jumpTo({ center: [-55.175, 5.835], zoom: 15 }));
    expect(await page.evaluate(() => (window as unknown as { __map: M }).__map.getLayoutProperty('houses', 'visibility'))).toBe('visible');
    await page.getByTestId('basemap').selectOption('satellite');
    await expect.poll(() => page.evaluate(() => (window as unknown as { __map: M }).__map.getLayoutProperty('satellite', 'visibility'))).toBe('visible');
  });

  test('controls come in groups that fold and stay folded', async ({ page }) => {
    await page.goto('/');
    for (const g of ['scenario', 'map', 'traffic', 'places', 'runs']) await expect(page.getByTestId(`sec-${g}`)).toBeVisible();
    // the what-if switches sit together
    const scenario = page.getByTestId('sec-scenario');
    for (const id of ['scenario', 'weather', 'bike', 'gold']) await expect(scenario.getByTestId(id)).toBeVisible();
    await expect(page.getByTestId('run-list')).toBeHidden();
    await page.getByTestId('sec-map').locator('summary').click();
    await expect(page.getByTestId('metric')).toBeHidden();
    await expect.poll(() => page.evaluate(() => localStorage.getItem('ui.sec.map'))).toBe('false');
    await page.reload();
    await expect(page.getByTestId('metric')).toBeHidden();
    await page.getByTestId('sec-map').locator('summary').click();
    await expect(page.getByTestId('metric')).toBeVisible();
  });

  test('side panels fold away and the map takes the room', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByTestId('map')).toHaveAttribute('data-ready', 'true');
    const width = () => page.evaluate(() => (window as unknown as { __map: { getCanvas: () => HTMLCanvasElement } }).__map.getCanvas().clientWidth);
    const before = await width();
    await page.getByTestId('toggle-controls').click();
    await page.getByTestId('toggle-details').click();
    await expect.poll(width).toBeGreaterThan(before + 500);
    await page.getByTestId('toggle-controls').click();
    await page.getByTestId('toggle-details').click();
    await expect(page.getByTestId('area-title')).toBeVisible();
  });

  test('details come in tabs; a scenario opens its tab', async ({ page }) => {
    await page.goto('/');
    await expect(page.getByTestId('tab-overview')).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByTestId('ranking')).toBeVisible();
    await expect(page.getByTestId('tab-traffic')).toBeVisible({ timeout: 60_000 });
    await page.getByTestId('tab-traffic').click();
    await expect(page.getByTestId('jams')).toBeVisible({ timeout: 60_000 });
    await expect(page.getByTestId('ranking')).toHaveCount(0);
    await page.getByTestId('gold').selectOption('none');
    await expect(page.getByTestId('tab-gold')).toHaveAttribute('aria-selected', 'true');
    await expect(page.getByTestId('gold-panel')).toBeVisible({ timeout: 60_000 });
    await page.getByTestId('gold').selectOption('off');
    await expect(page.getByTestId('tab-gold')).toHaveCount(0);
    await expect(page.getByTestId('tab-overview')).toHaveAttribute('aria-selected', 'true');
  });

  test('every car in the country at once (graphics card)', async ({ page }) => {
    test.setTimeout(180_000);
    await page.goto('/');
    await expect(page.getByTestId('map')).toHaveAttribute('data-ready', 'true');
    // with WebGL2 deck.gl draws all cars and the legend counts them; without it the app falls back to sampled cars
    await expect(page.getByTestId('fleet-driving').or(page.getByTestId('trips-hour'))).toBeVisible({ timeout: 120_000 });
  });

  test('a day seen a second time needs no new results from the server', async ({ page }) => {
    test.setTimeout(180_000);
    const asked: string[] = [];
    page.on('request', (r) => { if (/\/api\/runs\/\d+\/(traffic|trips|day|areas)\?/.test(r.url())) asked.push(r.url()); });
    await page.goto('/');
    await expect(page.getByTestId('step-hour')).toBeEnabled({ timeout: 60_000 });
    const slider = page.getByTestId('timeline');
    const label = page.getByTestId('time-label');
    const start = 8760 + 30 * 24 + 6;             // Sun 31 Jan 2027, 06:00
    // a day hour by hour on the timeline, waiting for each hour's jams (they may still be computed the first time)
    const walk = async () => {
      for (let h = 0; h <= 24; h++) {
        await slider.fill(String(start + h));
        await expect(label).toContainText(`· ${(6 + h) % 24}:00`);
        await expect(page.getByTestId('jams')).toContainText(`at ${(6 + h) % 24}:00`, { timeout: 60_000 });
      }
    };
    await page.getByTestId('tab-traffic').click();
    await walk();
    const firstDay = asked.length;
    await walk();                                   // the same day again: everything comes from the app's cache
    expect(firstDay).toBeGreaterThan(20);
    expect(asked.length - firstDay).toBeLessThan(3);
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
    await page.getByTestId('sec-runs').locator('summary').click();   // the runs group starts folded
    const item = page.getByTestId('run-list').locator('li', { hasText: `#${run.id} ` });
    await expect(item).toBeVisible(); // arrives through the live event, no reload
    await expect(item).toHaveAttribute('data-status', 'done', { timeout: 9 * 60_000 });
  });
});
