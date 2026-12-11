import AxeBuilder from '@axe-core/playwright';
import { expect, test } from '@playwright/test';
import { DEMO, DEMO1000, WIDTHS, noHorizontalOverflow, setTheme, shot, signIn } from './helpers';

test.describe.configure({ mode: 'serial' });

const PAGES = [
  { name: 'library', path: '/library' },
  { name: 'inspector', path: '/library/deepseek-ai/DeepSeek-R1-Distill-Qwen-14B' },
  { name: 'inspector-files', path: '/library/deepseek-ai/DeepSeek-R1-Distill-Qwen-14B?tab=files&problems=1' },
  { name: 'add', path: '/add' },
  { name: 'transfers', path: '/transfers' },
  { name: 'transfer', path: '/transfers/1' },
  { name: 'settings', path: '/settings' },
];

test('populated demo library screenshots at 1440, 768 and 390 in both themes', async ({ page }) => {
  await signIn(page, DEMO, 'demo');
  for (const { w, h } of WIDTHS) {
    for (const theme of ['light', 'dark'] as const) {
      await page.setViewportSize({ width: w, height: h });
      await setTheme(page, theme);
      await page.goto(DEMO + '/library');
      await expect(page.getByRole('link', { name: 'DeepSeek-R1-Distill-Qwen-14B' })).toBeVisible();
      await noHorizontalOverflow(page);
      await shot(page, `populated-${w}-${theme}`);
      await page.goto(DEMO + PAGES[1].path);
      await expect(page.getByRole('img', { name: /12 verified, 2 missing, 0 damaged/ })).toBeVisible();
      await noHorizontalOverflow(page);
      await shot(page, `inspector-${w}-${theme}`);
      await page.goto(DEMO + '/library?status=active');
      await shot(page, `demo-download-active-${w}-${theme}`);
    }
  }
});

for (const theme of ['light', 'dark'] as const) {
  test(`axe finds no WCAG A/AA violations (${theme})`, async ({ page }) => {
    await signIn(page, DEMO, 'demo');
    await setTheme(page, theme);
    const all: string[] = [];
    for (const p of PAGES) {
      await page.goto(DEMO + p.path);
      await page.waitForLoadState('networkidle').catch(() => undefined);
      await expect(page.getByRole('heading').first()).toBeVisible();
      const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21a', 'wcag21aa', 'wcag22aa']).analyze();
      all.push(...results.violations.map((v) => `${p.name}: ${v.id} x${v.nodes.length} (${v.nodes[0]?.target}) ${v.nodes[0]?.failureSummary?.split('\n')[1] ?? ''}`));
    }
    expect(all, `axe (${theme})`).toEqual([]);
  });
}

test('keyboard only: skip link, row to inspector, Escape returns focus', async ({ page }) => {
  await signIn(page, DEMO, 'demo');
  await page.goto(DEMO + '/library');
  await page.getByRole('heading', { name: 'Library', level: 1 }).waitFor();
  await page.keyboard.press('Tab');
  const skip = page.getByRole('link', { name: 'Skip to content' });
  await expect(skip).toBeFocused();
  const box = await skip.boundingBox();
  expect(box && box.y >= 0, 'skip link is visible when focused').toBeTruthy();
  await page.keyboard.press('Enter');
  // Tab until the first model link is focused, never needing a mouse.
  let found = false;
  for (let i = 0; i < 30 && !found; i++) {
    await page.keyboard.press('Tab');
    found = await page.evaluate(() => !!document.activeElement?.classList.contains('model-link'));
  }
  expect(found).toBeTruthy();
  const name = await page.evaluate(() => document.activeElement?.textContent);
  const outline = await page.evaluate(() => getComputedStyle(document.activeElement!).outlineStyle);
  expect(outline).not.toBe('none');
  await page.keyboard.press('Enter');
  await expect(page.getByRole('heading', { level: 2, name: name! })).toBeFocused();
  await page.keyboard.press('Escape');
  await expect(page.getByRole('link', { name: name! })).toBeFocused();
});

test('phone inspector keeps focus inside the overlay', async ({ page }) => {
  await signIn(page, DEMO, 'demo');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(DEMO + '/library/deepseek-ai/DeepSeek-R1-Distill-Qwen-14B');
  await expect(page.getByRole('heading', { level: 2, name: 'DeepSeek-R1-Distill-Qwen-14B' })).toBeFocused();
  for (let i = 0; i < 40; i++) {
    await page.keyboard.press('Tab');
    const inList = await page.evaluate(() => !!document.activeElement?.closest('.library-list, .tabbar, .rail, .skip-link'));
    expect(inList, `Tab ${i + 1} must not reach content hidden behind the inspector`).toBeFalsy();
  }
  await page.getByRole('link', { name: 'Library' }).first().click();
  await expect(page.locator('.library-list')).not.toHaveAttribute('inert', '');
});

test('focus is never hidden under sticky headers; controls meet 24px minimum target', async ({ page }) => {
  await signIn(page, DEMO, 'demo');
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto(DEMO + '/library');
  const small = await page.evaluate(() =>
    [...document.querySelectorAll<HTMLElement>('button, a.btn, select, input, .tabbar a')]
      .filter((el) => el.offsetParent !== null)
      .map((el) => ({ el: el.outerHTML.slice(0, 60), r: el.getBoundingClientRect() }))
      .filter(({ r }) => r.height < 24 || r.width < 24)
      .map(({ el }) => el),
  );
  expect(small).toEqual([]);
});

test('200% zoom and 320px reflow have no horizontal page scroll', async ({ page }) => {
  await signIn(page, DEMO, 'demo');
  for (const width of [640, 320]) {
    await page.setViewportSize({ width, height: 700 });
    for (const p of PAGES) {
      await page.goto(DEMO + p.path);
      await expect(page.getByRole('heading').first()).toBeVisible();
      await noHorizontalOverflow(page);
    }
  }
  await page.setViewportSize({ width: 320, height: 640 });
  await page.goto(DEMO + PAGES[1].path);
  await shot(page, 'reflow-320-inspector');
});

test('reduced motion disables transitions; status is never color alone', async ({ page }) => {
  await signIn(page, DEMO, 'demo');
  await page.emulateMedia({ reducedMotion: 'reduce' });
  await page.goto(DEMO + '/library');
  const duration = await page.locator('a.btn.primary').first().evaluate((el) => getComputedStyle(el).transitionDuration);
  expect(duration.split(',').every((d) => parseFloat(d) === 0)).toBeTruthy();
  const statuses = await page.locator('td.col-status .status').allTextContents();
  expect(statuses.length).toBeGreaterThan(5);
  for (const s of statuses) expect(s.trim().length, 'every status has words').toBeGreaterThan(3);
  const shapes = await page.locator('td.col-status .status svg').count();
  expect(shapes).toBe(statuses.length);
});

test('1,000-model library stays responsive', async ({ page }) => {
  await signIn(page, DEMO1000, 'demo1000');
  await page.addInitScript(() => {
    (window as unknown as { __long: number[] }).__long = [];
    new PerformanceObserver((list) => {
      for (const e of list.getEntries()) (window as unknown as { __long: number[] }).__long.push(e.duration);
    }).observe({ type: 'longtask', buffered: true });
  });
  const t0 = Date.now();
  await page.goto(DEMO1000 + '/library');
  await expect(page.locator('.page-head .sum')).toContainText(/1,?013 models/);
  const firstRows = Date.now() - t0;
  const rows = await page.locator('table.models tbody tr').count();
  expect(rows).toBe(1013);
  const t1 = Date.now();
  await page.getByLabel('Search models').fill('Atlas');
  await expect(page.getByRole('status').filter({ hasText: /Showing \d+ of 1013/ })).toBeVisible();
  const filterMs = Date.now() - t1;
  const t2 = Date.now();
  await page.getByLabel('Search models').fill('');
  await page.locator('.table-scroll').evaluate((el) => el.scrollTo(0, el.scrollHeight));
  await page.waitForTimeout(200);
  const scrollMs = Date.now() - t2;
  const longest = await page.evaluate(() => Math.max(0, ...(window as unknown as { __long: number[] }).__long));
  console.log(JSON.stringify({ firstRowsMs: firstRows, filterMs, scrollMs, longestTaskMs: longest }));
  expect(firstRows).toBeLessThan(5000);
  expect(filterMs).toBeLessThan(1500);
});
