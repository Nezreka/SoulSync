import { expect, test } from '@playwright/test';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';

const CSS = ['static/style.css', 'static/mobile.css', 'static/wishlist-premier.css']
  .map((file) => readFileSync(resolve(process.cwd(), file), 'utf8'))
  .join('\n');
const posters = readFileSync(
  resolve(process.cwd(), 'tests/layout/__fixtures__/video-wishlist-posters.fixture.txt'),
  'utf8',
);

for (const width of [320, 390, 900]) {
  test(`wishlist poster text remains readable within cards at ${width}px`, async ({ page }) => {
    await page.emulateMedia({ reducedMotion: 'reduce' });
    await page.setViewportSize({ width, height: 900 });
    await page.setContent(`<style>${CSS}</style>${posters}`);

    const cards = page.locator('.wlp-poster');
    await expect(cards).toHaveCount(2);
    for (const card of await cards.all()) {
      const overflow = await card
        .locator('.wlp-poster-title, .wlp-poster-meta')
        .evaluateAll((nodes) =>
          nodes.map((node) => {
            const range = document.createRange();
            range.selectNodeContents(node);
            const text = range.getBoundingClientRect();
            const box = node.getBoundingClientRect();
            return Math.max(text.right - box.right, text.bottom - box.bottom);
          }),
        );
      expect(overflow.map((px) => Math.max(0, Math.round(px)))).toEqual([0, 0]);

      const artwork = await card.locator('.wlp-poster-art').boundingBox();
      expect(artwork).not.toBeNull();
      expect(artwork!.width / artwork!.height).toBeCloseTo(2 / 3);
    }

    const [first, second] = await Promise.all(
      (await cards.all()).map((card) => card.boundingBox()),
    );
    expect(first && second).toBeTruthy();
    expect(
      first!.x + first!.width <= second!.x + 0.5 || first!.y + first!.height <= second!.y + 0.5,
    ).toBe(true);
  });
}
