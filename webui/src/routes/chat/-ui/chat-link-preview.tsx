import { memo, useEffect, useState } from 'react';
import { createPortal } from 'react-dom';

import { useTranslation } from '@/i18n';

import { fetchLinkPreview, type ChatLinkPreview } from '../-chat.api';

// a card under a message for the web links in it: site, title, blurb and
// picture, like chat.js's unfurl. built as React nodes (chat.js builds an
// html string), so nothing from the page we previewed is ever html here.

const URL_RE = /\bhttps:\/\/[^\s<>"']+[^\s<>"'.,;:!?)\]]/g;
const IMAGE_RE = /\.(png|jpe?g|gif|webp|avif|bmp|svg)(\?|#|$)/i;
// the renderer embeds these itself (players), a card would repeat it
const EMBEDDED_RE =
  /^https:\/\/((www\.|m\.|music\.)?youtube\.com|youtu\.be|open\.spotify\.com|(www\.)?deezer\.com|(on\.)?soundcloud\.com|filepost\.dev)\//i;
/** a message never grows more than this many cards */
export const MAX_PREVIEWS = 2;

/** the https links in a message worth a preview card */
export function previewLinks(text: string): string[] {
  const out: string[] = [];
  for (const m of String(text ?? '').matchAll(URL_RE)) {
    const url = m[0];
    if (IMAGE_RE.test(url) || EMBEDDED_RE.test(url) || out.includes(url)) continue;
    out.push(url);
    if (out.length >= MAX_PREVIEWS) break;
  }
  return out;
}

/** one fetch per link per session, shared by every message that has it */
const cache = new Map<string, Promise<ChatLinkPreview | null>>();
export function previewFor(
  url: string,
  fetcher: (u: string) => Promise<ChatLinkPreview | null> = fetchLinkPreview,
): Promise<ChatLinkPreview | null> {
  let p = cache.get(url);
  if (!p) {
    p = fetcher(url);
    cache.set(url, p);
  }
  return p;
}
export function clearPreviewCache() {
  cache.clear();
}

function safeHttps(v: string | undefined): string | undefined {
  return v && /^https:\/\//i.test(v) ? v : undefined;
}

/** how long a frame gets to load before we offer the new tab instead */
export const FRAME_PATIENCE_MS = 4500;

// the page in a box: sandboxed, no referrer, and cross-origin to us, so it
// can't reach this page. a site that refuses framing still "loads" (blank),
// so after a pause we say so and offer the tab.
const SANDBOX = 'allow-scripts allow-same-origin allow-forms allow-popups';

function hostOf(url: string): string {
  try {
    return new URL(url).hostname;
  } catch {
    return url;
  }
}

function InlineFrame({ url, onClose }: { url: string; onClose: () => void }) {
  const { t } = useTranslation();
  const [loaded, setLoaded] = useState(false);
  const [stuck, setStuck] = useState(false);
  const [round, setRound] = useState(0);
  const [big, setBig] = useState(false);
  useEffect(() => {
    setLoaded(false);
    setStuck(false);
    const timer = setTimeout(() => setStuck(true), FRAME_PATIENCE_MS);
    return () => clearTimeout(timer);
  }, [round]);
  return (
    <div className="chat-inline-web-frame">
      <div className="chat-inline-web-toolbar">
        <div
          className="chat-inline-web-ssl"
          title={t('chat.linkPreview.secureTitle', { defaultValue: 'Secure web preview' })}
        >
          <span className="chat-inline-ssl-lock">🔒</span> {hostOf(url)}
        </div>
        <div className="chat-inline-web-actions">
          <button
            type="button"
            className="chat-inline-web-btn"
            title={t('chat.linkPreview.reload', { defaultValue: 'Reload frame' })}
            aria-label={t('chat.linkPreview.reload', { defaultValue: 'Reload frame' })}
            onClick={() => setRound((n) => n + 1)}
          >
            ⟳
          </button>
          <button
            type="button"
            className="chat-inline-web-btn"
            title={t('chat.linkPreview.expandTitle', { defaultValue: 'Expand' })}
            aria-label={t('chat.linkPreview.expandAria', { defaultValue: 'Expand preview' })}
            onClick={() => setBig(true)}
          >
            ⛶
          </button>
          <a
            href={url}
            target="_blank"
            rel="noopener noreferrer"
            className="chat-inline-web-btn"
            title={t('chat.linkPreview.openTab', { defaultValue: 'Open in browser tab' })}
            aria-label={t('chat.linkPreview.openTab', { defaultValue: 'Open in browser tab' })}
          >
            ↗
          </a>
          <button
            type="button"
            className="chat-inline-web-btn chat-inline-web-btn--close"
            title={t('chat.linkPreview.closeInline', { defaultValue: 'Close inline preview' })}
            aria-label={t('chat.linkPreview.closeInline', { defaultValue: 'Close inline preview' })}
            onClick={onClose}
          >
            ✕
          </button>
        </div>
      </div>
      <div className="chat-inline-web-body">
        {!loaded && !stuck ? (
          <div className="chat-inline-web-loader">
            {t('chat.linkPreview.loading', { defaultValue: 'Loading preview…' })}
          </div>
        ) : null}
        <iframe
          key={round}
          src={url}
          title={t('chat.linkPreview.frameTitle', {
            defaultValue: 'Preview of {{host}}',
            host: hostOf(url),
          })}
          sandbox={SANDBOX}
          loading="lazy"
          referrerPolicy="no-referrer"
          onLoad={() => setLoaded(true)}
        />
        {stuck && !loaded ? (
          <div className="chat-inline-web-fallback">
            <span>
              {t('chat.linkPreview.fallbackLead', {
                defaultValue: "If this site won't show inside another page, ",
              })}
            </span>
            <a
              href={url}
              target="_blank"
              rel="noopener noreferrer"
              className="chat-inline-fallback-btn"
            >
              {t('chat.linkPreview.openNewTab', { defaultValue: 'Open in New Tab ↗' })}
            </a>
          </div>
        ) : null}
      </div>
      {big ? <WebModal url={url} onClose={() => setBig(false)} /> : null}
    </div>
  );
}

/** the bigger view (chat.js openWebPreviewModal), on the body: a message group can't hold a fixed box */
function WebModal({ url, onClose }: { url: string; onClose: () => void }) {
  const { t } = useTranslation();
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  return createPortal(
    <div
      className="chat-web-modal-overlay chat-web-modal-overlay--open"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        className="chat-web-modal-dialog"
        role="dialog"
        aria-modal="true"
        aria-label={t('chat.linkPreview.dialogAria', { defaultValue: 'Web preview' })}
      >
        <div className="chat-web-modal-header">
          <div className="chat-web-modal-title">
            <span className="chat-web-modal-lock">🔒</span>
            <span className="chat-web-modal-url">
              {hostOf(url)} ({url.slice(0, 50)}
              {url.length > 50 ? '…' : ''})
            </span>
          </div>
          <div className="chat-web-modal-actions">
            <button
              type="button"
              className="chat-web-modal-btn"
              title={t('chat.linkPreview.copyTitle', { defaultValue: 'Copy link' })}
              onClick={() => {
                void navigator.clipboard
                  ?.writeText(url)
                  .then(() =>
                    (globalThis as { showToast?: (m: string, t?: string) => void }).showToast?.(
                      t('chat.linkPreview.copied', { defaultValue: 'Copied link to clipboard!' }),
                      'success',
                    ),
                  );
              }}
            >
              {t('chat.linkPreview.copy', { defaultValue: '📋 Copy' })}
            </button>
            <a
              href={url}
              target="_blank"
              rel="noopener noreferrer"
              className="chat-web-modal-btn chat-web-modal-ext"
              title={t('chat.linkPreview.openNewTabTitle', { defaultValue: 'Open in a new tab' })}
            >
              {t('chat.linkPreview.external', { defaultValue: '↗ External' })}
            </a>
            <button
              type="button"
              className="chat-web-modal-btn chat-web-modal-close"
              title={t('chat.linkPreview.closeTitle', { defaultValue: 'Close preview' })}
              aria-label={t('chat.linkPreview.closeTitle', { defaultValue: 'Close preview' })}
              onClick={onClose}
            >
              ✕
            </button>
          </div>
        </div>
        <div className="chat-web-modal-body">
          <iframe
            className="chat-web-modal-iframe"
            src={url}
            title={t('chat.linkPreview.frameTitle', {
              defaultValue: 'Preview of {{host}}',
              host: hostOf(url),
            })}
            sandbox={SANDBOX}
            referrerPolicy="no-referrer"
          />
        </div>
      </div>
    </div>,
    document.body,
  );
}

function Card({ p, onClose }: { p: ChatLinkPreview; onClose: () => void }) {
  const { t } = useTranslation();
  const url = safeHttps(p.url);
  const [thumbOk, setThumbOk] = useState(true);
  const [framed, setFramed] = useState(false);
  if (!url) return null;
  // it lands in a style: a plain hex colour or the default
  const theme = /^#[0-9a-f]{3,8}$/i.test(String(p.theme_color ?? ''))
    ? p.theme_color!
    : 'var(--accent-light)';
  const site =
    p.site_name || p.domain || t('chat.linkPreview.website', { defaultValue: 'Website' });
  const image = safeHttps(p.image);
  return (
    <div className="chat-unfurl-card" style={{ ['--unfurl-color' as string]: theme }}>
      <div className="chat-unfurl-bar" />
      <div className="chat-unfurl-main">
        <div className="chat-unfurl-head">
          <span className="chat-unfurl-site">
            <span>{site}</span>
          </span>
          <div className="chat-unfurl-actions">
            {/* most big sites refuse to be framed: the server says so, and then there's no button */}
            {p.frameable === false ? null : (
              <button
                type="button"
                className={`chat-unfurl-btn chat-unfurl-btn--preview${framed ? ' chat-unfurl-btn--active' : ''}`}
                title={t('chat.linkPreview.inlinePreviewTitle', {
                  defaultValue: 'Open an inline preview',
                })}
                aria-expanded={framed}
                onClick={() => setFramed((f) => !f)}
              >
                {framed
                  ? t('chat.linkPreview.close', { defaultValue: '✕ Close' })
                  : t('chat.linkPreview.preview', { defaultValue: '👁 Preview' })}
              </button>
            )}
            <a
              href={url}
              target="_blank"
              rel="noopener noreferrer"
              className="chat-unfurl-btn"
              title={t('chat.linkPreview.openInBrowser', { defaultValue: 'Open in browser' })}
            >
              {t('chat.linkPreview.open', { defaultValue: '↗ Open' })}
            </a>
            <button
              type="button"
              className="chat-unfurl-btn chat-unfurl-btn--close"
              title={t('chat.linkPreview.dismiss', { defaultValue: 'Dismiss preview' })}
              aria-label={t('chat.linkPreview.dismiss', { defaultValue: 'Dismiss preview' })}
              onClick={onClose}
            >
              ✕
            </button>
          </div>
        </div>
        <a href={url} target="_blank" rel="noopener noreferrer" className="chat-unfurl-title">
          {p.title || url}
        </a>
        {p.description ? (
          <div className="chat-unfurl-desc">{String(p.description).slice(0, 260)}</div>
        ) : null}
        {image && thumbOk ? (
          <div className="chat-unfurl-thumb-wrap">
            <img
              className="chat-unfurl-thumb"
              src={image}
              alt=""
              loading="lazy"
              referrerPolicy="no-referrer"
              onError={() => setThumbOk(false)}
            />
          </div>
        ) : null}
        {/* in the text column: chat.js hung it on the card, a flex row, where it squeezed in beside */}
        {framed ? <InlineFrame url={url} onClose={() => setFramed(false)} /> : null}
      </div>
    </div>
  );
}

export const LinkPreviews = memo(function LinkPreviews({
  text,
  fetcher,
}: {
  text: string;
  fetcher?: (u: string) => Promise<ChatLinkPreview | null>;
}) {
  const links = previewLinks(text);
  const key = links.join(' ');
  const [cards, setCards] = useState<ChatLinkPreview[]>([]);
  const [closed, setClosed] = useState<ReadonlySet<string>>(() => new Set());
  useEffect(() => {
    if (!key) return;
    let alive = true;
    void Promise.all(key.split(' ').map((u) => previewFor(u, fetcher))).then((all) => {
      if (alive) setCards(all.filter((p): p is ChatLinkPreview => !!p));
    });
    return () => {
      alive = false;
    };
  }, [key, fetcher]);
  const shown = cards.filter((c) => !closed.has(c.url));
  if (!shown.length) return null;
  return (
    <>
      {shown.map((p) => (
        <Card key={p.url} p={p} onClose={() => setClosed((s) => new Set(s).add(p.url))} />
      ))}
    </>
  );
});
