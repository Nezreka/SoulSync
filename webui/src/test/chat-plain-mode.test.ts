import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { describe, expect, it } from 'vitest';

import { buildRoomPayload, plainMode } from '@/routes/chat/-chat.logic';

/**
 * one control, not two.
 *
 * every room message was enveloped, unconditionally, so a vanilla soulseek
 * client saw !SS1! and base64 and the person typing had no way to know. the
 * room LOOKED shared and was not.
 *
 * boulder's call on the shape: the room filter already says which world you
 * are in, so it picks the send format too. "soulsync only" means you are
 * talking to soulsync clients, so the envelope earns its keep. "all messages"
 * means you can SEE the vanilla users, and it would be a lie to look at them
 * while sending something they cannot read.
 *
 * the React chat page owns this since the handover (chat.js's _plainOn,
 * _tagRoomPayload and _syncModeBtn left with its page code): the same rules,
 * held against its own code.
 */

const read = (p: string) => readFileSync(resolve(process.cwd(), p), 'utf8');
const JS = read('static/chat.js');
const HTML = read('../webui/index.html');
const COMPOSER = read('src/routes/chat/-ui/chat-composer.tsx');
const USE_CHAT = read('src/routes/chat/-use-chat.ts');

type St = { view: 'room' | 'pm'; ssOnly: boolean; channel?: string; thread?: string | null };
function withState(st: St): boolean {
  return plainMode({
    isRoom: st.view === 'room',
    ssOnly: st.ssOnly,
    channelled: true,
    channel: st.channel ?? 'general',
    thread: st.thread ?? null,
  });
}

describe('the filter decides the send format', () => {
  it('showing everything sends plain text everyone can read', () => {
    expect(withState({ view: 'room', ssOnly: false })).toBe(true);
  });

  it('filtering to SoulSync sends the envelope', () => {
    expect(withState({ view: 'room', ssOnly: true })).toBe(false);
  });

  it('a channel other than #general keeps the envelope, it only exists in there', () => {
    expect(withState({ view: 'room', ssOnly: false, channel: 'general' })).toBe(true);
    expect(withState({ view: 'room', ssOnly: false, channel: 'bugs' })).toBe(false);
    expect(withState({ view: 'room', ssOnly: false, channel: 'general', thread: 't1' })).toBe(
      false,
    );
  });

  it('a PM is never plain-moded, it is already plaintext', () => {
    // offering the choice in a PM would imply PMs are enveloped, which they
    // are not — they must stay readable, and the ProveIt bots need literal text
    expect(withState({ view: 'pm', ssOnly: false })).toBe(false);
    expect(withState({ view: 'pm', ssOnly: true })).toBe(false);
  });
});

describe('there is no second switch', () => {
  it.each(['plainSend', '_toggleSendMode', 'chat-mode-btn'])('no leftover %s', (dead) => {
    expect(JS.includes(dead), `${dead} should be gone`).toBe(false);
    expect(COMPOSER.includes(dead), `${dead} should be gone`).toBe(false);
  });

  it('and no orphan button in the markup', () => {
    expect(HTML).not.toContain('data-chat-mode-btn');
  });
});

describe('what a plain send puts on the wire', () => {
  it('asks the server for plain and stops there', () => {
    // an avatar, a channel tag and a thread id all live INSIDE the envelope.
    // attaching them anyway would make the server refuse a message the user
    // had no way to know was tagged.
    const p = buildRoomPayload({
      text: 'hi',
      room: 'SoulSync',
      plain: true,
      channelled: true,
      channel: 'general',
      thread: { id: 't', name: 'x' },
      replyTo: { u: 'a', x: 'b' },
      editKey: null,
      avatar: 3,
      badge: 'crate digger',
    });
    expect(p).toEqual({ message: 'hi', room: 'SoulSync', plain: true });
  });

  it('suppresses typing indicators in plain mode to avoid base64 noise lines', () => {
    const typing = USE_CHAT.slice(USE_CHAT.indexOf('const noteTyping = useCallback('));
    expect(typing.slice(0, typing.indexOf('const sendProtocol'))).toContain('if (plain ||');
  });

  it('suppresses join beacons in plain mode and when user has no avatar', () => {
    const beacon = USE_CHAT.slice(
      USE_CHAT.indexOf('const sendJoinBeacon = useCallback('),
      USE_CHAT.indexOf('const refresh = useCallback('),
    );
    expect(beacon).toContain('if (plain) return;');
    expect(beacon).toContain('if (!av ||');
  });
});

describe('the hint explains the exception', () => {
  it("is in the page's composer, shown only for a plain room send", () => {
    expect(COMPOSER).toContain('className="chat-modehint"');
    expect(COMPOSER).toContain('p.canSend && p.isRoom && p.plain ? (');
  });

  it('hides the controls that cannot work without an envelope', () => {
    // the format bar, poll and GIF go with plain text; the np and wanted
    // cards are only offered when the page says cards can ride (cardsOk)
    for (const tool of ['<FormatToolbar', 'title="Start a room poll"', 'title="Send a GIF"']) {
      const at = COMPOSER.indexOf(tool);
      expect(at, tool).toBeGreaterThan(-1);
      expect(COMPOSER.slice(Math.max(0, at - 260), at), tool).toContain('!p.plain');
    }
  });
});
