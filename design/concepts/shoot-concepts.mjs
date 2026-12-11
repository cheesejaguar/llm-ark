// Captures concept sketches at 1440x900 and 390x844 in light and dark.
import { chromium } from '@playwright/test';
import path from 'node:path';
const root = path.dirname(new URL(import.meta.url).pathname);
const pages = process.argv.slice(2);
const browser = await chromium.launch();
for (const file of pages) {
  for (const [w, h] of [[1440, 900], [390, 844]]) {
    for (const theme of ['light', 'dark']) {
      const page = await browser.newPage({ viewport: { width: w, height: h } });
      await page.goto('file://' + path.join(root, file) + (theme === 'dark' ? '#dark' : ''));
      await page.evaluate(() => document.fonts.ready);
      const out = path.join(root, 'shots', `${file.replace('.html', '')}-${w}-${theme}.png`);
      await page.screenshot({ path: out });
      console.log(out);
      await page.close();
    }
  }
}
await browser.close();
