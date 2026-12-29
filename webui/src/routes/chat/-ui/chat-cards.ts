// shared-file cards. chat.js builds the card (escaped, https only: a hostile
// card on a non-https link renders as plain text); the buttons on it are
// data attributes, and this file answers them for the React page, the way
// chat.js's page-wide click handler does for its own.

import { t as i18nT } from '@/i18n';

import type { WantedCardInfo } from '../-chat.share';
import type { ChatMessage } from '../-chat.types';

import { chatMediaApi, type ChatMediaApi } from '../-chat.api';

type CardBuilder = (m: ChatMessage) => string | null;

interface CardPage {
  npCardHtml?: CardBuilder;
  wantCardHtml?: CardBuilder;
  overlayCardHtml?: CardBuilder;
  fileCardHtml?: CardBuilder;
  musicCardAction?: (target: Element) => boolean;
  /** adopt a shared overlay template (chat.js _adoptSharedOverlay) */
  adoptOverlay?: (button: Element) => void;
}

function page(): CardPage | null {
  return (globalThis as { ChatPage?: CardPage }).ChatPage ?? null;
}

function builder(): CardBuilder | null {
  const fn = page()?.fileCardHtml;
  return typeof fn === 'function' ? fn : null;
}

/**
 * the card a message draws as, by chat.js's precedence: now playing, then
 * wanted, then an overlay template, then a shared file. null: plain text.
 */
export function messageCardHtml(m: ChatMessage): string | null {
  const p = page();
  if (!p) return null;
  for (const build of [p.npCardHtml, p.wantCardHtml, p.overlayCardHtml]) {
    if (typeof build !== 'function') continue;
    try {
      const html = build(m);
      if (html) return html;
    } catch {
      /* a bad card falls through to the next, then to text */
    }
  }
  return isFileMessage(m) ? fileCardHtml(m) : null;
}

/** a message that should draw as a file card */
export function isFileMessage(m: ChatMessage): boolean {
  return !!(m.file && (m.file.n || m.file.url));
}

/** the card's html, or null to fall back to plain text (no builder, or it threw) */
export function fileCardHtml(m: ChatMessage): string | null {
  const build = builder();
  if (!build) return null;
  try {
    return build(m);
  } catch {
    return null;
  }
}

function toast(message: string, type: 'success' | 'error' | 'info' = 'info') {
  (globalThis as { showToast?: (m: string, t?: string) => void }).showToast?.(message, type);
}

function httpsUrl(v: string | null): string | null {
  return v && /^https:\/\//i.test(v) ? v : null;
}

/** an inline player in the card's slot; the button follows its state */
function mountPlayer(btn: HTMLElement, kind: 'audio' | 'video', url: string) {
  const card = btn.closest('.chat-file-card');
  const slot = card?.querySelector('.chat-file-slot');
  if (!card || !slot) return;
  const eq = card.querySelector('.chat-file-eq');
  const idle =
    kind === 'audio'
      ? i18nT('chat.cards.preview', { defaultValue: '▶ Preview' })
      : i18nT('chat.cards.playVideo', { defaultValue: '▶ Play Video' });
  const busy =
    kind === 'audio'
      ? i18nT('chat.cards.pause', { defaultValue: '⏸ Pause' })
      : i18nT('chat.cards.pauseVideo', { defaultValue: '⏸ Pause Video' });
  const existing = slot.querySelector<HTMLMediaElement>(kind);
  if (existing) {
    if (existing.paused) void existing.play().catch(() => undefined);
    else existing.pause();
    return;
  }
  const wrap = document.createElement('div');
  wrap.className = kind === 'audio' ? 'chat-file-player-wrap' : 'chat-file-video-wrap';
  const el = document.createElement(kind);
  el.className = kind === 'audio' ? 'chat-file-player' : 'chat-file-player chat-file-player--video';
  el.controls = true;
  el.preload = kind === 'audio' ? 'auto' : 'metadata';
  el.src = url;
  el.addEventListener('play', () => {
    btn.textContent = busy;
    eq?.classList.add('chat-file-eq--playing');
  });
  const stop = () => {
    btn.textContent = idle;
    eq?.classList.remove('chat-file-eq--playing');
  };
  el.addEventListener('pause', stop);
  el.addEventListener('ended', stop);
  wrap.appendChild(el);
  slot.replaceChildren(wrap);
  void el.play().catch(() => undefined);
}

async function saveToLibrary(btn: HTMLButtonElement, api: ChatMediaApi) {
  const url = httpsUrl(btn.getAttribute('data-chat-file-save'));
  if (!url || btn.disabled) return;
  const was = btn.textContent;
  btn.disabled = true;
  btn.textContent = i18nT('chat.cards.saving', { defaultValue: 'saving…' });
  try {
    const r = await api.importFile(
      url,
      btn.getAttribute('data-chat-file-name') ?? '',
      btn.getAttribute('data-chat-file-mime') ?? '',
    );
    if (!r.ok)
      throw new Error(i18nT('chat.api.importFailed', { defaultValue: 'Could not save that file' }));
    btn.textContent = i18nT('chat.cards.saved', { defaultValue: '✓ saved' });
    toast(
      r.auto_import
        ? i18nT('chat.cards.savedAuto', { defaultValue: '➕ Saved, auto-import will pick it up' })
        : i18nT('chat.cards.savedStaging', {
            defaultValue: '➕ Saved to your Staging folder, import it from the Import page',
          }),
      'success',
    );
  } catch (e) {
    btn.disabled = false;
    btn.textContent = was;
    toast(
      e instanceof Error
        ? e.message
        : i18nT('chat.api.importFailed', { defaultValue: 'Could not save that file' }),
      'error',
    );
  }
}

/**
 * a click inside the message list. true when a card button took it.
 * openImage shows the lightbox (React state on the page).
 */
export function handleCardClick(
  target: EventTarget | null,
  openImage: (url: string, title: string) => void,
  api: ChatMediaApi = chatMediaApi,
  onHaveWanted?: (user: string, title: string, artist: string) => void,
  onShareWanted?: (card: WantedCardInfo) => void,
): boolean {
  const el = target instanceof Element ? target : null;
  if (!el) return false;
  // now playing / wanted cards: their buttons run chat.js's own code
  // (stream, download, artist page, search, wishlist)
  if (el.closest('.chat-np-card, .chat-wanted-card')) {
    const have = el.closest('[data-chat-wanted-have]');
    if (have) {
      onHaveWanted?.(
        have.getAttribute('data-wanted-user') ?? '',
        have.getAttribute('data-wanted-title') ?? '',
        have.getAttribute('data-wanted-artist') ?? '',
      );
      return true;
    }
    const share = el.closest('[data-chat-wanted-share]');
    if (share) {
      // the card carries what the offer needs (chat.js _onShareWanted's reads)
      const card = share.closest('.chat-wanted-card');
      const at = (n: string) => card?.getAttribute(n) ?? '';
      onShareWanted?.({
        requester: share.getAttribute('data-wanted-user') ?? '',
        title: share.getAttribute('data-wanted-title') ?? '',
        artist: share.getAttribute('data-wanted-artist') ?? '',
        album: at('data-wanted-album'),
        type: at('data-wanted-type') || 'album',
        image: at('data-wanted-img'),
        artistImage: at('data-wanted-artist-img'),
        year: at('data-wanted-year'),
      });
      return true;
    }
    return !!page()?.musicCardAction?.(el);
  }
  const adopt = el.closest('[data-chat-overlay-add]');
  if (adopt) {
    // chat.js's own adopt (its card builder registered the template)
    const fn = page()?.adoptOverlay;
    if (typeof fn === 'function') fn(adopt);
    else
      toast(
        i18nT('chat.cards.templateGone', { defaultValue: 'That template is no longer on screen' }),
        'error',
      );
    return true;
  }
  if (!el.closest('.chat-file-card')) return false;
  let t = el.closest<HTMLElement>('[data-chat-file-audio]');
  if (t) {
    const url = httpsUrl(t.getAttribute('data-chat-file-audio'));
    if (url) mountPlayer(t, 'audio', url);
    return true;
  }
  t = el.closest<HTMLElement>('[data-chat-file-video]');
  if (t) {
    const url = httpsUrl(t.getAttribute('data-chat-file-video'));
    if (url) mountPlayer(t, 'video', url);
    return true;
  }
  t = el.closest<HTMLElement>('[data-chat-file-toggle-expand]');
  if (t) {
    const card = t.closest('.chat-file-card')!;
    const wrap = card.querySelector<HTMLElement>('.chat-file-expanded-preview');
    const btn = card.querySelector<HTMLElement>('[data-chat-file-toggle-expand].chat-card-btn');
    if (wrap) {
      const open = wrap.hidden !== false;
      wrap.hidden = !open;
      card.classList.toggle('chat-file-card--expanded', open);
      if (btn)
        btn.textContent = open
          ? i18nT('chat.cards.collapsePreview', { defaultValue: '🔼 Collapse Preview' })
          : i18nT('chat.cards.expandPreview', { defaultValue: '🖼 Expand Preview' });
    }
    return true;
  }
  t = el.closest<HTMLElement>('[data-chat-file-lightbox]');
  if (t) {
    const url = httpsUrl(t.getAttribute('data-chat-file-lightbox'));
    if (url)
      openImage(
        url,
        t.getAttribute('data-chat-file-title') ||
          i18nT('chat.cards.imagePreview', { defaultValue: 'Image Preview' }),
      );
    return true;
  }
  t = el.closest<HTMLElement>('[data-chat-copy-url]');
  if (t) {
    const url = t.getAttribute('data-chat-copy-url');
    if (url) {
      void navigator.clipboard
        ?.writeText(url)
        .then(() =>
          toast(
            i18nT('chat.cards.linkCopied', { defaultValue: 'Link copied to clipboard' }),
            'success',
          ),
        )
        .catch(() => undefined);
    }
    return true;
  }
  const save = el.closest<HTMLButtonElement>('[data-chat-file-save]');
  if (save) {
    void saveToLibrary(save, api);
    return true;
  }
  return false;
}
