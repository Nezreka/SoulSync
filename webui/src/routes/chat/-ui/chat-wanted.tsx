/**
 * post a Wanted / ISO card (chat.js's wanted drawer, same classes): search
 * the metadata sources (all, or one), pick a release or track, and it goes
 * to the room as a card. search waits for a pause in typing, and an older
 * answer never replaces a newer one.
 */
import { useEffect, useRef, useState } from 'react';

import { chatApi, type ChatApi } from '../-chat.api';
import { WANT_SOURCES, wantedItems, type WantedItem } from '../-chat.music';

export function ChatWanted({
  initial = '',
  api = chatApi,
  onClose,
  onPost,
}: {
  initial?: string;
  api?: Pick<ChatApi, 'metaSearch'>;
  onClose: () => void;
  /** false when the card couldn't go (the drawer stays open) */
  onPost: (item: WantedItem) => boolean;
}) {
  const [q, setQ] = useState(initial);
  const [src, setSrc] = useState('auto');
  const [res, setRes] = useState<{ items: WantedItem[] | null; error?: string; for: string }>({
    items: null,
    for: '',
  });
  const input = useRef<HTMLInputElement>(null);
  // an opening query (/want <words>) searches at once; typing waits for a pause
  const now = useRef(!!initial.trim());

  useEffect(() => {
    const text = q.trim();
    if (text.length < 2) {
      setRes({ items: null, for: '' });
      return;
    }
    let alive = true;
    const delay = now.current ? 0 : 350;
    now.current = false;
    const t = setTimeout(() => {
      setRes({ items: null, for: text });
      api
        .metaSearch(text, src)
        .then((data) => alive && setRes({ items: wantedItems(data), for: text }))
        .catch(
          (e: unknown) =>
            alive &&
            setRes({
              items: [],
              for: text,
              error: `Search failed: ${e instanceof Error ? e.message : String(e)}`,
            }),
        );
    }, delay);
    return () => {
      alive = false;
      clearTimeout(t);
    };
  }, [q, src, api]);

  const text = q.trim();
  const status =
    text.length < 2
      ? 'Type 2+ letters to search across metadata providers'
      : res.error
        ? res.error
        : res.items === null
          ? 'Searching metadata providers…'
          : !res.items.length
            ? `No releases found for "${text}"`
            : null;

  return (
    <>
      <div className="chat-peer-backdrop chat-want-backdrop visible" onClick={onClose} />
      <div
        className="chat-peer-drawer chat-want-drawer visible"
        role="dialog"
        aria-modal="true"
        aria-label="Post a Wanted card"
        onKeyDown={(e) => e.key === 'Escape' && onClose()}
      >
        <div className="chat-want-hero">
          <div className="chat-want-hero-top">
            <div className="chat-want-identity">
              <div className="chat-want-hero-icon">🔍</div>
              <div className="chat-want-title-wrap">
                <div className="chat-want-title">Post Wanted / ISO Card</div>
                <div className="chat-want-subtitle">
                  Search metadata &amp; post an In Search Of card to chat
                </div>
              </div>
            </div>
            <button
              type="button"
              className="chat-peer-close"
              title="Close (Esc)"
              aria-label="Close"
              onClick={onClose}
            >
              ×
            </button>
          </div>
          <div className="chat-want-search-bar">
            <span className="chat-want-search-icon">🔍</span>
            <input
              ref={input}
              type="text"
              className="chat-want-search-input"
              placeholder="Search track, album, EP or artist…"
              aria-label="Search track, album, EP or artist"
              autoComplete="off"
              autoFocus
              value={q}
              onChange={(e) => setQ(e.target.value)}
            />
            {q ? (
              <button
                type="button"
                className="chat-want-search-clear"
                title="Clear"
                aria-label="Clear"
                onClick={() => {
                  setQ('');
                  input.current?.focus();
                }}
              >
                ×
              </button>
            ) : null}
          </div>
          <div className="chat-want-sources-bar">
            {WANT_SOURCES.map(([k, label]) => (
              <button
                key={k}
                type="button"
                className={`chat-want-src-btn${src === k ? ' chat-want-src-btn--active' : ''}`}
                aria-pressed={src === k}
                onClick={() => setSrc(k)}
              >
                {label}
              </button>
            ))}
          </div>
        </div>
        <div className="chat-want-body">
          {status ? <div className="chat-want-status">{status}</div> : null}
          <div className="chat-want-results">
            {(res.items ?? []).map((item, i) => (
              <div className="chat-want-res-row" key={`${item.type}:${item.id}:${i}`}>
                {item.image_url ? (
                  <img className="chat-want-res-img" src={item.image_url} alt="" loading="lazy" />
                ) : (
                  <div className="chat-want-res-img chat-want-res-img--ph">
                    {item.type === 'track' ? '🎵' : '💿'}
                  </div>
                )}
                <div className="chat-want-res-meta">
                  <div className="chat-want-res-name">{item.name}</div>
                  <div className="chat-want-res-sub">
                    {item.artist_image ? (
                      <img
                        className="chat-wanted-artist-avatar"
                        src={item.artist_image}
                        alt=""
                        loading="lazy"
                      />
                    ) : null}
                    {item.artist}
                    {item.year ? ` · ${item.year}` : ''}
                  </div>
                  <div className="chat-want-res-badges">
                    <span className="chat-want-res-pill">{item.type.toUpperCase()}</span>
                    <span className="chat-want-res-pill chat-want-res-pill--src">
                      {item.source.toUpperCase()}
                    </span>
                  </div>
                </div>
                <button
                  type="button"
                  className="chat-card-btn chat-card-btn--primary"
                  onClick={() => {
                    if (onPost(item)) onClose();
                  }}
                >
                  ⭐ Post to Chat
                </button>
              </div>
            ))}
          </div>
        </div>
      </div>
    </>
  );
}
