import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';

/**
 * the chips chat.js's renderer draws under a link (▶ play, 🎵 jukebox,
 * spotify, deezer, soundcloud, image) used to work only on chat.js's own
 * page: its click handler drove them, so on the React page they were dead
 * buttons. the branches moved into one function both pages call.
 */

const JS = readFileSync(resolve(process.cwd(), 'static/chat.js'), 'utf8');

type EmbedAction = (target: Element, onJukebox?: (id: string) => void) => boolean;
// eslint-disable-next-line @typescript-eslint/no-implied-eval
const embedAction = new Function(
  `${extractFunction('esc', JS)}; var attr = esc; ${extractFunction('_embedAction', JS)}; return _embedAction;`,
)() as EmbedAction;

const ID = 'dQw4w9WgXcQ';
let host: HTMLDivElement;
beforeEach(() => {
  document.body.innerHTML = '';
  host = document.createElement('div');
  host.innerHTML =
    `<a class="chat-link" href="https://youtu.be/${ID}">link</a>` +
    ` <button type="button" class="chat-embed-chip chat-embed-chip--yt" data-chat-embed-yt="${ID}">▶ play</button>` +
    ` <button type="button" class="chat-embed-action chat-embed-action--jbx" data-chat-jbx-add="${ID}">🎵 jukebox</button>`;
  document.body.appendChild(host);
});

describe('the embed chips', () => {
  it('▶ play swaps in a no-cookie YouTube player, and ✕ puts the chips back', () => {
    expect(embedAction(host.querySelector('[data-chat-embed-yt]')!)).toBe(true);
    const frame = host.querySelector('iframe')!;
    expect(frame.getAttribute('src')).toBe(
      `https://www.youtube-nocookie.com/embed/${ID}?autoplay=1&rel=0&playsinline=1`,
    );
    // the bare 🎵 chip folds into the card's own button
    expect(host.querySelectorAll('[data-chat-jbx-add]')).toHaveLength(1);
    expect(embedAction(host.querySelector('[data-chat-embed-close]')!)).toBe(true);
    expect(host.querySelector('iframe')).toBeNull();
    expect(host.querySelector('[data-chat-embed-yt]')).not.toBeNull();
  });

  it('🎵 hands the id to the page that asked', () => {
    const onJukebox = vi.fn();
    expect(embedAction(host.querySelector('[data-chat-jbx-add]')!, onJukebox)).toBe(true);
    expect(onJukebox).toHaveBeenCalledWith(ID);
    // a page without a jukebox: still handled, nothing queued
    expect(embedAction(host.querySelector('[data-chat-jbx-add]')!)).toBe(true);
  });

  it('a Spotify chip opens the embed player, sized for a track', () => {
    host.innerHTML =
      '<button data-chat-embed-spotify="track/4uLU6hMCjMI75M1A2tKUQC">spotify</button>';
    expect(embedAction(host.querySelector('button')!)).toBe(true);
    const frame = host.querySelector('iframe')!;
    expect(frame.getAttribute('src')).toBe(
      'https://open.spotify.com/embed/track/4uLU6hMCjMI75M1A2tKUQC?utm_source=generator&theme=0',
    );
    expect(frame.getAttribute('height')).toBe('152');
    expect(frame.getAttribute('referrerpolicy')).toBe('no-referrer');
  });

  it('an image chip shows the image, its url kept inside the attribute', () => {
    host.innerHTML =
      '<button data-chat-embed-img="https://i.example.org/a.png?x=&quot;y">show</button>';
    expect(embedAction(host.querySelector('button')!)).toBe(true);
    const img = host.querySelector('img')!;
    expect(img.getAttribute('src')).toBe('https://i.example.org/a.png?x="y');
    expect(img.getAttribute('referrerpolicy')).toBe('no-referrer');
    expect(img.attributes.length).toBe(5);
  });

  it('anything else is not its business', () => {
    expect(embedAction(host.querySelector('a')!)).toBe(false);
  });
});
