import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * Sharing an overlay template into a chat room, client side.
 *
 * Boulder's ask: not a file attachment but a native one — pick a template, it
 * rides the message, the reader clicks it into their own Overlay Studio. Plus
 * the constraint that shapes the card: "there are some pieces of the overlay
 * that the user must manually download to use."
 *
 * Those pieces are the images. An image layer points at asset://<sha1> on the
 * SENDER's install, so the card has to say what will be missing BEFORE the
 * click, not after.
 *
 * Three functions in this file were invented before they were checked —
 * window.openVideoDetail, _lastMessages, sendRoomMessage — and each would have
 * produced a control that silently does nothing. The last group of tests here
 * exists to make that class of mistake fail loudly instead.
 */

const JS = readFileSync(resolve(process.cwd(), 'static/chat.js'), 'utf8');
const CSS = readFileSync(resolve(process.cwd(), 'static/style.css'), 'utf8');
// the page is React since the handover: the attach panel is chat-tools.tsx's
const TOOLS = readFileSync(resolve(process.cwd(), 'src/routes/chat/-ui/chat-tools.tsx'), 'utf8');
// ...and it sends through useChat's sendOverlay (chat.js's _sendOverlayShare
// left with its page code; the card and adopting it are still chat.js's)
const USE_CHAT = readFileSync(resolve(process.cwd(), 'src/routes/chat/-use-chat.ts'), 'utf8');
const SEND = USE_CHAT.slice(
  USE_CHAT.indexOf('const sendOverlay = useCallback('),
  USE_CHAT.indexOf('const retry = useCallback('),
);

const BLOCK = JS.slice(JS.indexOf('function _ovToast'), JS.indexOf('// ── shared file card'));

describe('the card', () => {
  it('says what the template IS before you commit to it', () => {
    expect(BLOCK).toContain('chat-overlay-name');
    expect(BLOCK).toContain("' layer' : ' layers'");
  });

  it('warns about images this install will not have, up front', () => {
    // Finding out after the click that half the layers paint nothing feels
    // like a broken import.
    expect(BLOCK).toContain('chat-overlay-warn');
    expect(BLOCK).toContain('you may not have');
  });

  it('says nothing about images when the template needs none', () => {
    // The common case must not be dressed as a warning.
    expect(BLOCK).toMatch(/assets \?/);
  });

  it('colours the warning amber, not red', () => {
    // Missing art is a thing to know, not a failure: the template still
    // imports and still renders everything else.
    const rule = CSS.slice(
      CSS.indexOf('.chat-overlay-warn'),
      CSS.indexOf('.chat-overlay-warn') + 160,
    );
    expect(rule).toContain('#f1c40f');
  });
});

describe('the definition has to survive from render to click', () => {
  it('keeps it in a registry rather than an attribute', () => {
    // A few KB of JSON cannot ride a data- attribute the way the file card's
    // url can.
    expect(BLOCK).toContain('_rememberOverlayShare');
    expect(BLOCK).toContain('data-chat-overlay-add="\' + key + \'"');
  });

  it('bounds that registry', () => {
    // A busy room would otherwise hold every template ever scrolled past for
    // the life of the tab.
    expect(JS).toContain('OVERLAY_SHARE_KEEP');
    expect(JS).toContain('_overlayShares.order.shift()');
  });

  it('says so plainly when the key has aged out', () => {
    expect(BLOCK).toContain('That template is no longer on screen');
  });
});

describe('adopting one', () => {
  it('reports the missing images after the success, not instead of it', () => {
    // It really was added. It just has holes the sender has to fill.
    expect(BLOCK).toContain('missing_assets');
    expect(BLOCK).toContain('ask the sender for them');
    expect(BLOCK).toMatch(/Added "' \+ d\.name/);
  });

  it('restores the button when it fails, rather than leaving it dead', () => {
    expect(BLOCK).toContain('btn.disabled = false; btn.textContent = was;');
  });
});

describe('sending one', () => {
  it('is offered beside Upload, which is the same gesture', () => {
    const attach = TOOLS.slice(TOOLS.indexOf('export function AttachPanel'));
    expect(attach.indexOf('Share an overlay')).toBeGreaterThan(attach.indexOf('Upload a file'));
  });

  it('refuses in a PM, where an envelope-only message would arrive as nothing', () => {
    // PMs are sent as plaintext by design.
    expect(SEND).toContain("v?.kind !== 'room'");
    expect(SEND).toContain('can only be shared in a room');
    // and never as plain text, which has no envelope either
    expect(SEND).toContain('can only be shared in SoulSync format');
  });

  it('surfaces the server reason, which names the half that did not fit', () => {
    // the api client turns the server's error into the thrown message;
    // without one, the localized fallback is shown
    expect(SEND).toContain('e instanceof Error && e.message');
    expect(SEND).toContain('chat.logic.overlayShareFailed');
  });
});
