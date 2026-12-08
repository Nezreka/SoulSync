// shared-file cards. chat.js builds the card (escaped, https only: a hostile
// card on a non-https link renders as plain text); the buttons on it are
// data attributes, and this file answers them for the React page, the way
// chat.js's page-wide click handler does for its own.

import type { ChatMessage } from '../-chat.types';

import { chatMediaApi, type ChatMediaApi } from '../-chat.api';

type CardBuilder = (m: ChatMessage) => string;

function builder(): CardBuilder | null {
  const page = (globalThis as { ChatPage?: { fileCardHtml?: CardBuilder } }).ChatPage;
  return typeof page?.fileCardHtml === 'function' ? page.fileCardHtml : null;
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
  const idle = kind === 'audio' ? '▶ Preview' : '▶ Play Video';
  const busy = kind === 'audio' ? '⏸ Pause' : '⏸ Pause Video';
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
  btn.textContent = 'saving…';
  try {
    const r = await api.importFile(
      url,
      btn.getAttribute('data-chat-file-name') ?? '',
      btn.getAttribute('data-chat-file-mime') ?? '',
    );
    if (!r.ok) throw new Error('Could not save that file');
    btn.textContent = '✓ saved';
    toast(
      r.auto_import
        ? '➕ Saved, auto-import will pick it up'
        : '➕ Saved to your Staging folder, import it from the Import page',
      'success',
    );
  } catch (e) {
    btn.disabled = false;
    btn.textContent = was;
    toast(e instanceof Error ? e.message : 'Could not save that file', 'error');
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
): boolean {
  const el = target instanceof Element ? target : null;
  if (!el || !el.closest('.chat-file-card')) return false;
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
      if (btn) btn.textContent = open ? '🔼 Collapse Preview' : '🖼 Expand Preview';
    }
    return true;
  }
  t = el.closest<HTMLElement>('[data-chat-file-lightbox]');
  if (t) {
    const url = httpsUrl(t.getAttribute('data-chat-file-lightbox'));
    if (url) openImage(url, t.getAttribute('data-chat-file-title') || 'Image Preview');
    return true;
  }
  t = el.closest<HTMLElement>('[data-chat-copy-url]');
  if (t) {
    const url = t.getAttribute('data-chat-copy-url');
    if (url) {
      void navigator.clipboard
        ?.writeText(url)
        .then(() => toast('Link copied to clipboard', 'success'))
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
