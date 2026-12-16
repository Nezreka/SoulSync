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
  it('the #chat-page root fills the React host, so the composer stays on screen', () => {
    // chat.js's #chat-page was the .page itself; the React root sits inside
    // the host, and without a height the container grew with the room
    expect(rule('.root')).toMatch(/height:\s*100%/);
  });

  it("the page's overlays end with the page, above the floating buttons", () => {
    expect(rule('.root')).toMatch(/position:\s*relative/);
  });

  it('the jukebox panel scrolls inside its cap instead of running over Watch Together', () => {
    expect(rule('.jbxPanel')).toMatch(/overflow-y:\s*auto/);
  });

  it("the rail's now card stacks, and its words take the card's width", () => {
    expect(rule('.jbxNow')).toMatch(/flex-direction:\s*column/);
    expect(rule('.jbxNow .jbxNowMain')).toMatch(/width:\s*100%/);
  });

  it("a queue row's vote drops under its title instead of squeezing it", () => {
    expect(rule('.jbxRow')).toMatch(/flex-wrap:\s*wrap/);
  });

  it("the channel wrappers step aside on the sideways strip, so it lays out chat.js's flat buttons", () => {
    const at = css.indexOf('@media (max-width: 1040px)');
    expect(at).toBeGreaterThan(-1);
    const block = css.slice(at, css.indexOf('\n}\n', at));
    expect(block).toMatch(/\.chanGroup,\s*\.chanRow,\s*\.arcSide\s*\{\s*display:\s*contents/);
  });

  it("the channel's bell has room beside the name, and the episode row wraps on a phone", () => {
    expect(rule('.chanRow .chanBtn')).toMatch(/padding-right:\s*30px/);
    expect(rule('.watchSe')).toMatch(/flex-wrap:\s*wrap/);
  });
});
