import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

/**
 * Every function the overlay-share feature calls has to actually exist.
 *
 * Three were invented before being checked in a single session —
 * window.openVideoDetail, _lastMessages, sendRoomMessage — and each produced a
 * control that silently did nothing when clicked. The bug is always the same
 * shape and always invisible to a syntax check, so this is the cheap test that
 * would have caught all three.
 *
 * The share side is the React chat page's since the handover (chat.js's
 * picker and _sendOverlayShare left with its page code): the picker is
 * chat-tools.tsx's OverlayPicker, the send is useChat's sendOverlay. What a
 * click does is pinned in -ui/chat-tools.test.tsx; this holds the shape.
 */

const read = (p: string) => readFileSync(resolve(process.cwd(), p), 'utf8');
const TOOLS = read('src/routes/chat/-ui/chat-tools.tsx');
const USE_CHAT = read('src/routes/chat/-use-chat.ts');
const API = read('src/routes/chat/-chat.api.ts');
const CSS = read('static/style.css');

const PICKER = TOOLS.slice(TOOLS.indexOf('export function OverlayPicker'));
const SEND = USE_CHAT.slice(
  USE_CHAT.indexOf('const sendOverlay = useCallback('),
  USE_CHAT.indexOf('const retry = useCallback('),
);

describe('the pieces it leans on exist', () => {
  it('slices the code it means to', () => {
    expect(PICKER.length).toBeGreaterThan(200);
    expect(SEND).toContain('async (name: string, definition: unknown)');
  });

  it.each(['overlayTemplates:', 'overlayTemplate:'])('the media api has %s', (name) => {
    expect(API).toContain(name);
  });
});

describe('and it invents nothing', () => {
  it.each(['sendRoomMessage(', '_lastMessages', 'openVideoDetail(', 'loadRoom('])(
    'does not call %s',
    (invented) => {
      expect(PICKER.includes(invented) || SEND.includes(invented)).toBe(false);
    },
  );

  it('reaches the room endpoint through the payload builder every send uses', () => {
    expect(SEND).toContain('buildRoomPayload({');
    expect(SEND).toContain('api.send(payload)');
  });

  it('refreshes the way the composer does', () => {
    expect(SEND).toContain('void refresh();');
  });
});

/**
 * the picker is a modal, not a prompt(). three things silently kill a
 * modal: markup that stops matching the styles, css nobody wrote, and cards
 * that show names instead of previews. one test each.
 */
describe('the overlay picker is a real modal', () => {
  it('does not ask through prompt() or alert()', () => {
    expect(PICKER).not.toMatch(/\bprompt\(/);
    expect(PICKER).not.toMatch(/\balert\(/);
  });

  it('is a dialog in the same shell as the other chat dialogs', () => {
    expect(PICKER).toContain('className="chat-settings-overlay"');
    expect(PICKER).toContain('className="chat-settings-modal chat-ovl-modal"');
    expect(PICKER).toContain('role="dialog"');
    expect(PICKER).toContain('className="chat-ovl-grid"');
  });

  it.each([
    '.chat-ovl-grid',
    '.chat-ovl-card',
    '.chat-ovl-shot',
    '.chat-ovl-cardname',
    '.chat-ovl-empty',
  ])('%s is actually styled', (cls) => {
    expect(
      CSS.includes(`${cls} `) ||
        CSS.includes(`${cls},`) ||
        CSS.includes(`${cls}.`) ||
        CSS.includes(`${cls}:`) ||
        CSS.includes(`${cls}\n`),
      `${cls} has no rule`,
    ).toBe(true);
  });

  it('shows a rendered example of each template, not just its name', () => {
    expect(PICKER).toContain('/api/video/overlays/templates/');
    expect(PICKER).toContain('/thumb');
    expect(PICKER).toContain('<img');
  });

  it('keeps posters at 2:3 so the preview is not cropped', () => {
    const rule = CSS.slice(CSS.indexOf('.chat-ovl-shot {'), CSS.indexOf('.chat-ovl-shot img'));
    expect(rule).toContain('aspect-ratio: 2 / 3');
  });

  it('survives a thumb that fails to render', () => {
    // the route 404s when pillow can't render; a broken image icon reads as a
    // broken template
    expect(PICKER).toContain('onError=');
    expect(PICKER).toContain('is-noshot');
    expect(CSS).toContain('.chat-ovl-shot.is-noshot::after');
  });

  it('reads the fields the templates endpoint really returns', () => {
    // layer_count and kind come from list_overlay_templates
    expect(PICKER).toContain('row.layer_count');
    expect(PICKER).toContain('d.templates');
  });

  it('says something useful when you have no templates yet', () => {
    expect(PICKER).toContain('chat-ovl-empty');
    expect(PICKER).toMatch(/no overlay templates yet/i);
  });

  it('closes on Escape and unbinds the listener again', () => {
    expect(PICKER).toContain("e.key === 'Escape'");
    expect(PICKER).toContain("removeEventListener('keydown'");
  });
});
