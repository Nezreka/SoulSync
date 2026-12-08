import { memo, useEffect, useState } from 'react';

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

function Card({ p, onClose }: { p: ChatLinkPreview; onClose: () => void }) {
  const url = safeHttps(p.url);
  const [thumbOk, setThumbOk] = useState(true);
  if (!url) return null;
  // it lands in a style: a plain hex colour or the default
  const theme = /^#[0-9a-f]{3,8}$/i.test(String(p.theme_color ?? ''))
    ? p.theme_color!
    : 'var(--accent-light)';
  const site = p.site_name || p.domain || 'Website';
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
            <a
              href={url}
              target="_blank"
              rel="noopener noreferrer"
              className="chat-unfurl-btn"
              title="Open in browser"
            >
              ↗ Open
            </a>
            <button
              type="button"
              className="chat-unfurl-btn chat-unfurl-btn--close"
              title="Dismiss preview"
              aria-label="Dismiss preview"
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
