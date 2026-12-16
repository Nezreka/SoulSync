import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * #2671: scrolled, the player's sticky header sat over the Settings heading
 * at 86% with a blur, so the heading showed through and read as the search
 * bar overlapping it. once the page moves the bar is solid. jsdom has no
 * layout, so this pins the css.
 */

const CSS = readFileSync(resolve(process.cwd(), 'src/routes/player/-ui/player.module.css'), 'utf8');

function rule(selector: string): string {
  const at = CSS.indexOf(`${selector} {`);
  expect(at, selector).toBeGreaterThan(-1);
  return CSS.slice(at, CSS.indexOf('}', at));
}

describe('player header once scrolled (#2671)', () => {
  it('stays sticky at the top', () => {
    const head = rule('.header');
    expect(head).toMatch(/position: sticky;/);
    expect(head).toMatch(/top: 0;/);
  });

  it('is a solid surface, nothing shows through', () => {
    const scrolled = rule(".header[data-scrolled='true']");
    expect(scrolled).toMatch(/background: var\(--pl-bg\);/);
    expect(scrolled).not.toMatch(/rgba\(/);
    expect(scrolled).not.toMatch(/backdrop-filter/);
  });
});
