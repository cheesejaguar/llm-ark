import { expect, type Cookie, type Page } from '@playwright/test';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));

export const STACK = process.env.E2E_DIR ?? '/tmp/llm-ark-e2e';
export const APP = 'http://127.0.0.1:8791';
export const DEMO = 'http://127.0.0.1:8792';
export const DEMO1000 = 'http://127.0.0.1:8793';
export const HUB = 'http://127.0.0.1:8790';
export const SHOTS = process.env.E2E_SHOTS ?? path.resolve(here, '../../docs/screenshots');
export const PASSWORD = 'e2e passphrase for the keeper';

export function setupCode(name: 'app' | 'demo' | 'demo1000') {
  return fs.readFileSync(path.join(STACK, `${name}.code`), 'utf8').trim();
}

// Keep one signed-in session per test service in the worker. A fresh context per
// scenario still isolates local storage without exhausting the IP login budget.
const sessions = new Map<string, Cookie[]>();

/** Signs in, creating the admin with the stack's setup-code file on first visit. */
export async function signIn(page: Page, base: string, name: 'app' | 'demo' | 'demo1000') {
  const cookies = sessions.get(base);
  if (cookies) await page.context().addCookies(cookies);
  await page.goto(base + '/');
  const heading = page.getByRole('heading', { level: 1 });
  await expect(heading).toBeVisible();
  const text = await heading.textContent();
  if (text?.includes('Create the admin account')) {
    await page.getByLabel('Setup code').fill(setupCode(name));
    await page.getByLabel('Username').fill('keeper');
    await page.getByLabel('Password', { exact: true }).fill(PASSWORD);
    await page.getByLabel('Repeat password').fill(PASSWORD);
    await page.getByRole('button', { name: 'Create admin and sign in' }).click();
  } else if (text?.includes('Sign in')) {
    await page.getByLabel('Username').fill('keeper');
    await page.getByLabel('Password').fill(PASSWORD);
    await page.getByRole('button', { name: 'Sign in' }).click();
  }
  await expect(page.getByRole('heading', { level: 1 })).not.toHaveText(/Sign in|Create the admin/);
  sessions.set(base, await page.context().cookies(base));
}

export async function setTheme(page: Page, theme: 'light' | 'dark') {
  await page.emulateMedia({ colorScheme: theme, reducedMotion: 'reduce' });
  await page.evaluate((t) => localStorage.setItem('llm-ark-theme', t), theme);
  await page.evaluate((t) => document.documentElement.setAttribute('data-theme', t), theme);
}

export async function shot(page: Page, name: string) {
  fs.mkdirSync(SHOTS, { recursive: true });
  await page.evaluate(() => document.fonts.ready);
  await page.screenshot({ path: path.join(SHOTS, `${name}.png`) });
}

export async function noHorizontalOverflow(page: Page) {
  const overflow = await page.evaluate(() => document.documentElement.scrollWidth - document.documentElement.clientWidth);
  expect(overflow, 'page must not scroll sideways').toBeLessThanOrEqual(1);
}

export const WIDTHS = [
  { w: 1440, h: 900 },
  { w: 768, h: 1024 },
  { w: 390, h: 844 },
] as const;
