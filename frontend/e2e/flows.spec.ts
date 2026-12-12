import AxeBuilder from '@axe-core/playwright';
import { expect, test, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { APP, HUB, STACK, WIDTHS, noHorizontalOverflow, setTheme, shot, signIn } from './helpers';

test.describe.configure({ mode: 'serial' });

async function captureMatrix(page: Page, state: string, url: string, ready: (p: Page) => Promise<void>) {
  for (const { w, h } of WIDTHS) {
    for (const theme of ['light', 'dark'] as const) {
      await page.setViewportSize({ width: w, height: h });
      await setTheme(page, theme);
      await page.goto(url);
      await ready(page);
      await noHorizontalOverflow(page);
      await shot(page, `${state}-${w}-${theme}`);
    }
  }
  await page.setViewportSize({ width: 1440, height: 900 });
}

test('first run: admin with setup code, then explicit archive enrollment', async ({ page }) => {
  await page.goto(APP + '/');
  await expect(page.getByRole('heading', { name: 'Create the admin account' })).toBeVisible();
  await page.getByLabel('Setup code').fill('not-the-code-0000000000000000');
  await page.getByLabel('Username').fill('keeper');
  await page.getByLabel('Password', { exact: true }).fill('e2e passphrase for the keeper');
  await page.getByLabel('Repeat password').fill('e2e passphrase for the keeper');
  await page.getByRole('button', { name: 'Create admin and sign in' }).click();
  await expect(page.getByRole('alert')).toContainText('not valid');
  await signIn(page, APP, 'app');
  await expect(page.getByRole('heading', { name: 'Set up your archive' })).toBeVisible();
  await expect(page.getByText('Archive folder found. Not set up yet.')).toBeVisible();
  await page.getByRole('button', { name: /as the archive/ }).click();
  await expect(page.getByRole('heading', { name: 'No models yet' })).toBeVisible();
  await captureMatrix(page, 'empty', APP + '/library', async (p) => {
    await expect(p.getByRole('heading', { name: 'No models yet' })).toBeVisible();
  });
});

test('add a public model by URL, confirm the pinned commit, archive it', async ({ page }) => {
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  page.on('console', (msg) => {
    if (['error', 'warning'].includes(msg.type())) errors.push(msg.text());
  });
  await signIn(page, APP, 'app');
  await page.getByRole('link', { name: 'Add model' }).first().click();
  await page.getByLabel('Hugging Face model').fill('https://huggingface.co/acme/toy-llm');
  await page.getByRole('button', { name: 'Look up' }).click();
  const card = page.getByRole('region', { name: 'acme/toy-llm' });
  await expect(card).toBeVisible();
  await expect(card).toContainText('resolved to this commit');
  await expect(card).toContainText('apache-2.0 (declared)');
  await expect(card).toContainText('Public. No token needed.');
  await expect(card).toContainText('Not saved yet.');
  await page.getByLabel('Branch, tag or commit').fill('main');
  await expect(card).toHaveCount(0);
  await expect(page.getByRole('button', { name: /^Archive / })).toHaveCount(0);
  await page.getByRole('button', { name: 'Look up' }).click();
  await expect(card).toBeVisible();
  await page.getByLabel('Hugging Face model').fill('acme/toy-llm');
  await expect(card).toHaveCount(0);
  await page.getByRole('button', { name: 'Look up' }).click();
  await expect(card).toBeVisible();
  await expect(page).toHaveTitle(/Add model/);
  await shot(page, 'reviewed-commit');
  await page.getByRole('button', { name: /^Archive / }).click();
  await expect(page).toHaveURL(/\/transfers\/\d+/);
  await expect(page.getByText('Saved and verified.')).toBeVisible({ timeout: 60_000 });
  await page.getByRole('button', { name: 'Open in library' }).click();
  await expect(page).toHaveURL(/\/library\/acme\/toy-llm\?rev=[0-9a-f]{40}$/);
  await expect(page.getByRole('heading', { name: 'toy-llm', level: 2 })).toBeVisible();
  await expect(page.getByRole('img', { name: /6 verified, 0 missing, 0 damaged/ })).toBeVisible();
  expect(errors).toEqual([]);
  await page.goto(APP + '/library/acme/toy-llm?rev=' + '0'.repeat(40));
  await expect(page.getByText('This revision is no longer in the library.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Verify offline' })).toHaveCount(0);
  await page.goto(APP + '/settings');
  await page.getByRole('button', { name: 'Back up catalog now' }).click();
  await expect(page.getByText(/Latest backup · catalog-/)).toBeVisible();
});

test('gated model explains how to get access', async ({ page }) => {
  await signIn(page, APP, 'app');
  await page.goto(APP + '/add');
  await page.getByLabel('Hugging Face model').fill('meta/gated-llm');
  await page.getByRole('button', { name: 'Look up' }).click();
  await expect(page.getByRole('alert')).toContainText('This model is gated');
  await expect(page.getByRole('alert')).toContainText('Request access');
  await expect(page.getByRole('link', { name: 'Add a token in Settings' })).toBeVisible();
});

test('monitor a transfer with real bytes, phase and per-file progress', async ({ page }) => {
  await signIn(page, APP, 'app');
  await page.goto(APP + '/add');
  await page.getByLabel('Hugging Face model').fill('acme/slow-llm');
  await page.getByRole('button', { name: 'Look up' }).click();
  await page.getByRole('button', { name: /^Archive / }).click();
  await expect(page).toHaveURL(/\/transfers\/\d+/);
  const transferUrl = page.url();
  await expect(page.getByRole('progressbar', { name: 'Transfer progress' })).toBeVisible({ timeout: 20_000 });
  await expect(page.getByRole('status').filter({ hasText: /Downloading · .* of 36\.0 MB/ })).toBeVisible();
  await expect(page.getByRole('region', { name: 'Files' })).toContainText('model-00001-of-00002.safetensors');
  await captureMatrix(page, 'download-active', transferUrl, async (p) => {
    await expect(p.getByRole('heading', { name: 'acme/slow-llm' })).toBeVisible();
  });
  await page.goto(APP + '/library');
  await expect(page.getByRole('row', { name: /slow-llm/ })).toBeVisible();
  await page.goto(transferUrl);
  await expect(page.getByText('Saved and verified.')).toBeVisible({ timeout: 60_000 });
});

test('filter and sort the library; the inspector keeps the filter', async ({ page }) => {
  await signIn(page, APP, 'app');
  await page.goto(APP + '/library?view=list');
  await page.getByLabel('Search models').fill('slow');
  await expect(page.getByRole('row')).toHaveCount(2); // header + one model
  await expect(page).toHaveURL(/view=list&q=slow|q=slow/);
  await page.getByRole('link', { name: 'slow-llm' }).click();
  await expect(page.getByRole('heading', { name: 'slow-llm', level: 2 })).toBeFocused();
  await expect(page).toHaveURL(/\/library\/acme\/slow-llm\?.*q=slow/);
  await page.getByRole('button', { name: 'Close details' }).click();
  await expect(page).toHaveURL(/\/library\?.*q=slow/);
  await expect(page.getByRole('link', { name: 'slow-llm' })).toBeFocused();
  await page.getByLabel('Search models').fill('');
  await page.getByLabel('Status').selectOption('attention');
  await expect(page.getByRole('heading', { name: 'No models match' })).toBeVisible();
  await page.getByRole('button', { name: 'Clear filters' }).first().click();
  await page.getByRole('button', { name: 'Size' }).click();
  await expect(page.getByRole('columnheader', { name: 'Size' })).toHaveAttribute('aria-sort', /descending|ascending/);
});

test('verify offline rehashes and reports the result', async ({ page }) => {
  await signIn(page, APP, 'app');
  await page.goto(APP + '/library/acme/toy-llm');
  await page.getByRole('button', { name: 'Verify offline' }).click();
  await expect(page.getByText('Verification queued')).toBeVisible();
  await page.goto(APP + '/transfers');
  await page.getByRole('region', { name: /Recent|Active/ }).getByRole('link', { name: 'acme/toy-llm' }).first().click();
  await expect(page.getByText(/Archive intact\. 6 files match their recorded hashes\./)).toBeVisible({ timeout: 30_000 });
});

test('verify all queues one offline verification per saved revision', async ({ page }) => {
  await signIn(page, APP, 'app');
  await page.goto(APP + '/library');
  await page.getByRole('button', { name: 'Verify all' }).click();
  const dialog = page.getByRole('dialog', { name: /Verify 2 models offline\?/ });
  await expect(dialog).toContainText('Nothing is downloaded or changed');
  await dialog.getByRole('button', { name: /^Verify / }).click();
  await expect(page.getByText(/Queued 2 verifications/)).toBeVisible();
  await page.goto(APP + '/transfers');
  await expect(page.getByText('Verify offline').first()).toBeVisible();
});

test('recover from a failed download with Retry download', async ({ page, request }) => {
  await request.post(HUB + '/__admin/break');
  await signIn(page, APP, 'app');
  await page.goto(APP + '/add');
  await page.getByLabel('Hugging Face model').fill('acme/flaky-llm');
  await page.getByRole('button', { name: 'Look up' }).click();
  await page.getByRole('button', { name: /^Archive / }).click();
  await expect(page.getByRole('alert')).toContainText('did not match its own hashes', { timeout: 60_000 });
  await expect(page.getByRole('button', { name: 'Retry download' })).toBeVisible();
  await page.goto(APP + '/library');
  await expect(page.getByRole('row', { name: /flaky-llm/ })).toContainText('Download failed');
  await page.goBack();
  await request.post(HUB + '/__admin/heal');
  await page.getByRole('button', { name: 'Retry download' }).click();
  await expect(page.getByText('Saved and verified.')).toBeVisible({ timeout: 60_000 });
});

test('Discover lists Hugging Face models and knows what you already keep', async ({ page }) => {
  await signIn(page, APP, 'app');
  await page.goto(APP + '/discover?channel=popular');
  await expect(page.getByRole('heading', { name: 'Most downloaded', level: 1 })).toBeVisible();
  await expect(page.getByRole('status').filter({ hasText: /Listing from Hugging Face/ })).toBeVisible({ timeout: 20_000 });
  const row = page.getByRole('listitem').filter({ hasText: 'toy-llm' });
  await expect(row.getByRole('link', { name: 'In your archive' })).toBeVisible();
  const gated = page.getByRole('listitem').filter({ hasText: 'gated-llm' });
  await expect(gated).toContainText('gated');
  await gated.getByRole('link', { name: /Add… meta\/gated-llm/ }).click();
  await expect(page).toHaveURL(/\/add\?repo=meta%2Fgated-llm/);
  await expect(page.getByRole('alert')).toContainText('This model is gated');
});

test('archive share offline: the UI stays usable and says nothing was written', async ({ page }) => {
  await signIn(page, APP, 'app');
  const archive = path.join(STACK, 'app', 'archive');
  const parked = archive + '.parked';
  fs.renameSync(archive, parked);
  try {
    await page.goto(APP + '/library');
    await page.getByRole('button', { name: 'Check again' }).click().catch(() => undefined);
    await expect(page.getByRole('alert').filter({ hasText: 'Archive share missing. No files written.' })).toBeVisible({ timeout: 20_000 });
    await expect(page.getByRole('link', { name: 'toy-llm' })).toBeVisible();
    await captureMatrix(page, 'share-offline', APP + '/library', async (p) => {
      await expect(p.getByText('Archive share missing. No files written.')).toBeVisible({ timeout: 20_000 });
    });
  } finally {
    fs.renameSync(parked, archive);
  }
  await page.goto(APP + '/library');
  const again = page.getByRole('button', { name: 'Check again' });
  if (await again.isVisible().catch(() => false)) await again.click();
  await expect(page.getByText('Archive share missing. No files written.')).toHaveCount(0, { timeout: 20_000 });
  await expect(page.getByLabel('Archive capacity')).toContainText('ready');
});

test('local collection → offline import → runtime commands and independent export', async ({ page }) => {
  await signIn(page, APP, 'app');
  await page.goto(APP + '/add');
  await page.getByRole('button', { name: 'Local collection' }).click();
  await page.getByRole('button', { name: 'Scan collection' }).click();
  await expect(page.getByText('Example weights.gguf')).toBeVisible();
  await shot(page, 'local-import');
  await page.getByRole('button', { name: 'Import offline' }).click();
  await page.getByRole('link', { name: 'Open in library' }).click({ timeout: 30000 });
  await expect(page.getByText('Local file hashes match.')).toBeVisible();
  await expect(page.getByRole('button', { name: 'Check for new revision' })).toHaveCount(0);
  await page.getByText('Use this model', { exact: true }).click();
  await page.getByLabel('Archive path on the runtime machine').fill('/mnt/user/Model Archive');
  await expect(page.locator('pre')).toContainText('ollama create');
  await page.getByRole('combobox', { name: 'Runtime', exact: true }).selectOption('LM Studio');
  await expect(page.locator('pre')).toContainText('--copy');
  await page.getByRole('combobox', { name: 'Runtime', exact: true }).selectOption('llama.cpp');
  await expect(page.locator('pre')).toContainText("llama-cli -m '/mnt/user/Model Archive/");
  await page.setViewportSize({width:390, height:844});
  await noHorizontalOverflow(page);
  await page.getByText('Use this model', { exact: true }).evaluate(el => el.scrollIntoView());
  await shot(page, 'runtime-mobile');
  await page.getByRole('button', { name: 'Export verified copy' }).click();
  await expect(page.getByText('Exported and verified.')).toBeVisible({ timeout: 30000 });
});

test('set and pause weekly checks and verify accessibility', async ({ page }) => {
  await signIn(page, APP, 'app');
  await page.goto(APP + '/settings');
  await page.getByRole('combobox', { name: 'Verify all revisions' }).selectOption('weekly');
  await page.getByRole('combobox', { name: 'Day of week' }).selectOption('2');
  await page.getByLabel('Pause after the current revision').check();
  await page.getByRole('button', { name: 'Save maintenance settings' }).click();
  await expect(page.getByText('Maintenance settings saved')).toBeVisible();
  await page.reload();
  await expect(page.getByRole('combobox', { name: 'Day of week' })).toHaveValue('2');
  await expect(page.getByLabel('Pause after the current revision')).toBeChecked();
  const results = await new AxeBuilder({ page }).withTags(['wcag2a', 'wcag2aa', 'wcag21aa', 'wcag22aa']).analyze();
  expect(results.violations.map(item => item.id)).toEqual([]);
  await page.locator('#maintenance-title').evaluate(el => el.scrollIntoView());
  await shot(page, 'maintenance');
  await page.setViewportSize({ width: 320, height: 720 });
  await page.locator('#maintenance-title').evaluate(el => el.scrollIntoView());
  await shot(page, 'maintenance-mobile');
  await noHorizontalOverflow(page);
});
