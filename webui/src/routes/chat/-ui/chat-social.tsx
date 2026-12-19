/**
 * Friends, Blocklist and Bookmarks (chat.js's social drawer, same classes).
 * three local lists, kept in this browser under chat.js's keys: add someone
 * by name, filter, and from a row browse their files, message them, or take
 * them off the list. a block hides their room lines and DMs at once.
 */
import { useState } from 'react';

import type { SocialTab } from '../-chat.side';

import { Avatar } from './chat-messages';
import styles from './chat-page.module.css';
import { flipList, onList, readList } from './chat-user-card';

function toast(message: string, type: 'success' | 'info' = 'success') {
  (globalThis as { showToast?: (m: string, t?: string) => void }).showToast?.(message, type);
}

const TABS: { id: SocialTab; icon: string; label: string; add: string; placeholder: string }[] = [
  {
    id: 'friends',
    icon: '⭐',
    label: 'Friends',
    add: 'ADD FRIEND',
    placeholder: 'Enter Soulseek username to add as friend…',
  },
  {
    id: 'blocked',
    icon: '🚫',
    label: 'Blocked',
    add: 'BLOCK USER',
    placeholder: 'Enter Soulseek username to block…',
  },
  {
    id: 'bookmarks',
    icon: '📚',
    label: 'Bookmarks',
    add: 'BOOKMARK PEER',
    placeholder: 'Enter Soulseek username to bookmark…',
  },
];

const EMPTY: Record<SocialTab, [string, string]> = {
  friends: [
    'No friends yet',
    "Add friends using the box above, or ⭐ Friend on anyone's card in chat.",
  ],
  blocked: [
    'No blocked users',
    'Blocked users have their room messages and private messages hidden.',
  ],
  bookmarks: [
    'No saved peers yet',
    'Bookmark someone while browsing their files, or add their name above.',
  ],
};

const UNIT: Record<SocialTab, string> = {
  friends: 'friend',
  blocked: 'blocked',
  bookmarks: 'peer',
};

export function ChatSocial({
  tab: firstTab,
  online,
  avatars,
  onClose,
  onChanged,
  onUser,
  onBrowse,
  onMessage,
}: {
  tab: SocialTab;
  /** who's in the room now */
  online: readonly string[];
  avatars: Readonly<Record<string, number>>;
  onClose: () => void;
  /** a list changed: the page re-reads blocks and friends */
  onChanged: () => void;
  onUser: (name: string) => void;
  onBrowse: (name: string) => void;
  onMessage: (name: string) => void;
}) {
  const [tab, setTab] = useState<SocialTab>(firstTab);
  const [name, setName] = useState('');
  const [filter, setFilter] = useState('');
  const [, bump] = useState(0);

  const lists = {
    friends: readList('friends'),
    blocked: readList('blocked'),
    bookmarks: readList('bookmarks'),
  };
  const here = new Set(online.map((u) => u.toLowerCase()));
  const f = filter.trim().toLowerCase();
  const items = lists[tab].filter((u) => !f || u.toLowerCase().includes(f));
  const meta = TABS.find((t) => t.id === tab)!;

  const change = (list: SocialTab, who: string) => {
    flipList(list, who);
    bump((n) => n + 1);
    onChanged();
  };

  const add = () => {
    const who = name.trim();
    if (!who) return;
    if (!onList(tab, who)) change(tab, who);
    toast(
      tab === 'friends'
        ? `Added ${who} to friends`
        : tab === 'blocked'
          ? `Blocked ${who}`
          : `Bookmarked peer ${who}`,
      tab === 'blocked' ? 'info' : 'success',
    );
    setName('');
  };

  return (
    <>
      <div className="chat-peer-backdrop chat-social-backdrop visible" onClick={onClose} />
      <div
        className="chat-peer-drawer chat-social-drawer visible"
        role="dialog"
        aria-modal="true"
        aria-label="Social & Lists"
        onKeyDown={(e) => e.key === 'Escape' && onClose()}
      >
        <div className="chat-social-hero">
          <div className="chat-social-hero-top">
            <div className="chat-social-identity">
              <div className="chat-social-hero-icon">👥</div>
              <div className="chat-social-title-wrap">
                <div className="chat-social-title">Social &amp; Lists</div>
                <div className="chat-social-subtitle">
                  Local Friends, Blocklist &amp; Bookmarked Peers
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
          <div className="chat-social-nav-tabs" role="tablist">
            {TABS.map((t) => (
              <button
                key={t.id}
                type="button"
                role="tab"
                aria-selected={tab === t.id}
                className={`chat-social-nav-tab${tab === t.id ? ' chat-social-nav-tab--active' : ''}`}
                onClick={() => {
                  setTab(t.id);
                  setFilter('');
                }}
              >
                <span className="chat-social-tab-icon">{t.icon}</span> {t.label}{' '}
                <span className="chat-social-tab-pill">{lists[t.id].length}</span>
              </button>
            ))}
          </div>
        </div>
        <form
          className="chat-social-add-box"
          onSubmit={(e) => {
            e.preventDefault();
            add();
          }}
        >
          <div className="chat-social-add-label">{meta.add}</div>
          <div className="chat-social-add-input-wrap">
            <input
              className="chat-social-add-input"
              type="text"
              placeholder={meta.placeholder}
              aria-label={meta.placeholder}
              autoComplete="off"
              spellCheck={false}
              autoFocus
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
            <button type="submit" className="chat-social-submit-btn" disabled={!name.trim()}>
              + Add
            </button>
          </div>
        </form>
        <div className="chat-social-filter-bar">
          <div className="chat-social-search-wrap">
            <span className="chat-social-search-icon">🔍</span>
            <input
              className="chat-social-filter-input"
              type="text"
              placeholder="Filter list…"
              aria-label="Filter list"
              autoComplete="off"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
          </div>
          <span className="chat-social-total-count">
            {items.length} {UNIT[tab]}
            {items.length === 1 ? '' : 's'}
          </span>
        </div>
        <div className="chat-social-scroll-body">
          {!items.length ? (
            <div className="chat-social-empty">
              <div className={styles.socialEmptyIcon}>{meta.icon}</div>
              <div className={styles.socialEmptyTitle}>
                {f ? 'No matches found' : EMPTY[tab][0]}
              </div>
              <div>{f ? `No ${tab} match "${filter.trim()}"` : EMPTY[tab][1]}</div>
            </div>
          ) : (
            items.map((u) => {
              const on = here.has(u.toLowerCase());
              const sub =
                tab === 'friends'
                  ? `⭐ Friend • ${on ? 'Online in room' : 'Soulseek user'}`
                  : tab === 'blocked'
                    ? '🚫 Blocked • Chat & PMs hidden'
                    : `📚 Saved Peer${on ? ' • Online in room' : ''}`;
              return (
                <div className="chat-social-row" key={u}>
                  <div className="chat-social-row-av">
                    <span className={`chat-user-av ${styles.socialAv}`}>
                      <Avatar user={u} av={avatars[u]} className={styles.socialFace} />
                      {/* only someone in the room gets the dot: green on every face read as everyone online */}
                      {on ? <span className="chat-user-dot" aria-label="in the room" /> : null}
                    </span>
                  </div>
                  <div className="chat-social-row-info">
                    <button
                      type="button"
                      className={`chat-social-row-name ${styles.socialName}`}
                      title="View user card"
                      onClick={() => onUser(u)}
                    >
                      {u}
                    </button>
                    <div className="chat-social-row-sub">{sub}</div>
                  </div>
                  <div className="chat-social-row-actions">
                    {tab !== 'blocked' ? (
                      <>
                        <button
                          type="button"
                          className="chat-social-action-btn"
                          title="Browse their files"
                          onClick={() => onBrowse(u)}
                        >
                          📁 Browse
                        </button>
                        <button
                          type="button"
                          className="chat-social-action-btn"
                          title="Send direct message"
                          onClick={() => onMessage(u)}
                        >
                          💬 Message
                        </button>
                      </>
                    ) : null}
                    <button
                      type="button"
                      className="chat-social-action-btn chat-social-action-btn--danger"
                      aria-label={`${tab === 'blocked' ? 'Unblock' : 'Remove'} ${u}`}
                      onClick={() => {
                        change(tab, u);
                        toast(
                          tab === 'friends'
                            ? `Removed ${u} from friends`
                            : tab === 'blocked'
                              ? `Unblocked ${u}`
                              : `Removed bookmark for ${u}`,
                          'info',
                        );
                      }}
                    >
                      {tab === 'blocked' ? 'Unblock' : tab === 'friends' ? '✕ Remove' : '★ Remove'}
                    </button>
                  </div>
                </div>
              );
            })
          )}
        </div>
      </div>
    </>
  );
}
