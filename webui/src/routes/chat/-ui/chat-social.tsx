/**
 * Friends, Blocklist and Bookmarks (chat.js's social drawer, same classes).
 * three local lists, kept in this browser under chat.js's keys: add someone
 * by name, filter, and from a row browse their files, message them, or take
 * them off the list. a block hides their room lines and DMs at once.
 */
import { useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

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
    get label() {
      return i18nT('chat.social.tabFriends', { defaultValue: 'Friends' });
    },
    get add() {
      return i18nT('chat.social.addFriend', { defaultValue: 'ADD FRIEND' });
    },
    get placeholder() {
      return i18nT('chat.social.placeholderFriend', {
        defaultValue: 'Enter Soulseek username to add as friend…',
      });
    },
  },
  {
    id: 'blocked',
    icon: '🚫',
    get label() {
      return i18nT('chat.social.tabBlocked', { defaultValue: 'Blocked' });
    },
    get add() {
      return i18nT('chat.social.addBlock', { defaultValue: 'BLOCK USER' });
    },
    get placeholder() {
      return i18nT('chat.social.placeholderBlock', {
        defaultValue: 'Enter Soulseek username to block…',
      });
    },
  },
  {
    id: 'bookmarks',
    icon: '📚',
    get label() {
      return i18nT('chat.social.tabBookmarks', { defaultValue: 'Bookmarks' });
    },
    get add() {
      return i18nT('chat.social.addBookmark', { defaultValue: 'BOOKMARK PEER' });
    },
    get placeholder() {
      return i18nT('chat.social.placeholderBookmark', {
        defaultValue: 'Enter Soulseek username to bookmark…',
      });
    },
  },
];

function emptyText(tab: SocialTab): [string, string] {
  if (tab === 'friends')
    return [
      i18nT('chat.social.emptyFriendsTitle', { defaultValue: 'No friends yet' }),
      i18nT('chat.social.emptyFriendsHint', {
        defaultValue: "Add friends using the box above, or ⭐ Friend on anyone's card in chat.",
      }),
    ];
  if (tab === 'blocked')
    return [
      i18nT('chat.social.emptyBlockedTitle', { defaultValue: 'No blocked users' }),
      i18nT('chat.social.emptyBlockedHint', {
        defaultValue: 'Blocked users have their room messages and private messages hidden.',
      }),
    ];
  return [
    i18nT('chat.social.emptyBookmarksTitle', { defaultValue: 'No saved peers yet' }),
    i18nT('chat.social.emptyBookmarksHint', {
      defaultValue: 'Bookmark someone while browsing their files, or add their name above.',
    }),
  ];
}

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
  const { t } = useTranslation();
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
  const meta = TABS.find((entry) => entry.id === tab)!;
  const [emptyTitle, emptyHint] = emptyText(tab);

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
        ? i18nT('chat.social.toastFriendAdded', {
            defaultValue: 'Added {{name}} to friends',
            name: who,
          })
        : tab === 'blocked'
          ? i18nT('chat.social.toastBlocked', { defaultValue: 'Blocked {{name}}', name: who })
          : i18nT('chat.social.toastBookmarked', {
              defaultValue: 'Bookmarked peer {{name}}',
              name: who,
            }),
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
        aria-label={t('chat.social.drawerTitle', { defaultValue: 'Social & Lists' })}
        onKeyDown={(e) => e.key === 'Escape' && onClose()}
      >
        <div className="chat-social-hero">
          <div className="chat-social-hero-top">
            <div className="chat-social-identity">
              <div className="chat-social-hero-icon">👥</div>
              <div className="chat-social-title-wrap">
                <div className="chat-social-title">
                  {t('chat.social.drawerTitle', { defaultValue: 'Social & Lists' })}
                </div>
                <div className="chat-social-subtitle">
                  {t('chat.social.subtitle', {
                    defaultValue: 'Local Friends, Blocklist & Bookmarked Peers',
                  })}
                </div>
              </div>
            </div>
            <button
              type="button"
              className="chat-peer-close"
              title={t('chat.social.closeHint', { defaultValue: 'Close (Esc)' })}
              aria-label={t('common.action.close', { defaultValue: 'Close' })}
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
              {t('chat.social.addButton', { defaultValue: '+ Add' })}
            </button>
          </div>
        </form>
        <div className="chat-social-filter-bar">
          <div className="chat-social-search-wrap">
            <span className="chat-social-search-icon">🔍</span>
            <input
              className="chat-social-filter-input"
              type="text"
              placeholder={t('chat.social.filterPlaceholder', { defaultValue: 'Filter list…' })}
              aria-label={t('chat.social.filterAria', { defaultValue: 'Filter list' })}
              autoComplete="off"
              value={filter}
              onChange={(e) => setFilter(e.target.value)}
            />
          </div>
          <span className="chat-social-total-count">
            {tab === 'friends'
              ? t('chat.social.countFriends', {
                  count: items.length,
                  defaultValue_one: '{{count}} friend',
                  defaultValue_other: '{{count}} friends',
                })
              : tab === 'blocked'
                ? t('chat.social.countBlocked', {
                    count: items.length,
                    defaultValue_one: '{{count}} blocked',
                    defaultValue_other: '{{count}} blocked',
                  })
                : t('chat.social.countBookmarks', {
                    count: items.length,
                    defaultValue_one: '{{count}} peer',
                    defaultValue_other: '{{count}} peers',
                  })}
          </span>
        </div>
        <div className="chat-social-scroll-body">
          {!items.length ? (
            <div className="chat-social-empty">
              <div className={styles.socialEmptyIcon}>{meta.icon}</div>
              <div className={styles.socialEmptyTitle}>
                {f ? t('chat.social.noMatches', { defaultValue: 'No matches found' }) : emptyTitle}
              </div>
              <div>
                {f
                  ? tab === 'friends'
                    ? t('chat.social.noMatchFriends', {
                        defaultValue: 'No friends match "{{query}}"',
                        query: filter.trim(),
                      })
                    : tab === 'blocked'
                      ? t('chat.social.noMatchBlocked', {
                          defaultValue: 'No blocked match "{{query}}"',
                          query: filter.trim(),
                        })
                      : t('chat.social.noMatchBookmarks', {
                          defaultValue: 'No bookmarks match "{{query}}"',
                          query: filter.trim(),
                        })
                  : emptyHint}
              </div>
            </div>
          ) : (
            items.map((u) => {
              const on = here.has(u.toLowerCase());
              const sub =
                tab === 'friends'
                  ? t('chat.social.subFriend', {
                      defaultValue: '⭐ Friend • {{status}}',
                      status: on
                        ? t('chat.social.onlineInRoom', { defaultValue: 'Online in room' })
                        : t('chat.social.soulseekUser', { defaultValue: 'Soulseek user' }),
                    })
                  : tab === 'blocked'
                    ? t('chat.social.subBlocked', {
                        defaultValue: '🚫 Blocked • Chat & PMs hidden',
                      })
                    : on
                      ? t('chat.social.subBookmarkOnline', {
                          defaultValue: '📚 Saved Peer • Online in room',
                        })
                      : t('chat.social.subBookmark', { defaultValue: '📚 Saved Peer' });
              return (
                <div className="chat-social-row" key={u}>
                  <div className="chat-social-row-av">
                    <span className={`chat-user-av ${styles.socialAv}`}>
                      <Avatar user={u} av={avatars[u]} className={styles.socialFace} />
                      {/* only someone in the room gets the dot: green on every face read as everyone online */}
                      {on ? (
                        <span
                          className="chat-user-dot"
                          aria-label={t('chat.social.inRoomAria', { defaultValue: 'in the room' })}
                        />
                      ) : null}
                    </span>
                  </div>
                  <div className="chat-social-row-info">
                    <button
                      type="button"
                      className={`chat-social-row-name ${styles.socialName}`}
                      title={t('chat.social.viewCardHint', { defaultValue: 'View user card' })}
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
                          title={t('chat.social.browseHint', {
                            defaultValue: 'Browse their files',
                          })}
                          onClick={() => onBrowse(u)}
                        >
                          {t('chat.social.browse', { defaultValue: '📁 Browse' })}
                        </button>
                        <button
                          type="button"
                          className="chat-social-action-btn"
                          title={t('chat.social.messageHint', {
                            defaultValue: 'Send direct message',
                          })}
                          onClick={() => onMessage(u)}
                        >
                          {t('chat.social.message', { defaultValue: '💬 Message' })}
                        </button>
                      </>
                    ) : null}
                    <button
                      type="button"
                      className="chat-social-action-btn chat-social-action-btn--danger"
                      aria-label={
                        tab === 'blocked'
                          ? t('chat.social.unblockAria', {
                              defaultValue: 'Unblock {{name}}',
                              name: u,
                            })
                          : t('chat.social.removeAria', {
                              defaultValue: 'Remove {{name}}',
                              name: u,
                            })
                      }
                      onClick={() => {
                        change(tab, u);
                        toast(
                          tab === 'friends'
                            ? i18nT('chat.social.toastFriendRemoved', {
                                defaultValue: 'Removed {{name}} from friends',
                                name: u,
                              })
                            : tab === 'blocked'
                              ? i18nT('chat.social.toastUnblocked', {
                                  defaultValue: 'Unblocked {{name}}',
                                  name: u,
                                })
                              : i18nT('chat.social.toastBookmarkRemoved', {
                                  defaultValue: 'Removed bookmark for {{name}}',
                                  name: u,
                                }),
                          'info',
                        );
                      }}
                    >
                      {tab === 'blocked'
                        ? t('chat.social.unblock', { defaultValue: 'Unblock' })
                        : tab === 'friends'
                          ? t('chat.social.removeFriend', { defaultValue: '✕ Remove' })
                          : t('chat.social.removeBookmark', { defaultValue: '★ Remove' })}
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
