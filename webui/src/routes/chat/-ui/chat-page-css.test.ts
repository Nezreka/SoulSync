import { describe, expect, it } from 'vitest';

import css from './chat-page.module.css?raw';

// jsdom has no layout, so the measured fixes are pinned as text. each was
// found with a real browser (see scrap/CHAT_REACT_PORT.md).

function rule(selector: string): string {
  const at = css.indexOf(`${selector} {`);
  expect(at, `${selector} rule`).toBeGreaterThan(-1);
  return css.slice(at, css.indexOf('}', at));
}

describe('chat page css', () => {
  it("the list's inner wrapper grows with its messages (else the list stops pinning to the newest)", () => {
    // .chat-scroll is a flex column; a shrinkable child is squeezed to the
    // column height, never changes size, and the resize observer goes quiet
    expect(rule('.scrollInner')).toMatch(/flex-shrink:\s*0/);
  });

  it('off-screen groups skip layout, with a remembered size so scrolling stays steady', () => {
    const r = rule('.group');
    expect(r).toMatch(/content-visibility:\s*auto/);
    expect(r).toMatch(/contain-intrinsic-size:\s*auto\s+\d+px/);
  });

  // measured in chromium at 1440 and 390 (dec 15): each was an overflow
  it('the jukebox bar sizes to its controls on its own row (Add sat past the frame)', () => {
    expect(rule('.jbxTop .jbxBar')).toMatch(/flex:\s*0 1 auto/);
  });

  it("the rail's now card stacks, and its words take the card's width", () => {
    expect(rule('.jbxNow')).toMatch(/flex-direction:\s*column/);
    expect(rule('.jbxNow .jbxNowMain')).toMatch(/width:\s*100%/);
  });

  it("a queue row's vote drops under its title instead of squeezing it", () => {
    expect(rule('.jbxRow')).toMatch(/flex-wrap:\s*wrap/);
  });

  it("the channel's bell has room beside the name, and the episode row wraps on a phone", () => {
    expect(rule('.chanRow .chanBtn')).toMatch(/padding-right:\s*30px/);
    expect(rule('.watchSe')).toMatch(/flex-wrap:\s*wrap/);
  });
});
