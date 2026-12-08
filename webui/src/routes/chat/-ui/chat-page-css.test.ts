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
    expect(rule('.page :global(.chat-scroll-inner)')).toMatch(/flex-shrink:\s*0/);
  });

  it('off-screen groups skip layout, with a remembered size so scrolling stays steady', () => {
    const r = rule('.page :global(.chat-group)');
    expect(r).toMatch(/content-visibility:\s*auto/);
    expect(r).toMatch(/contain-intrinsic-size:\s*auto\s+\d+px/);
  });
});
