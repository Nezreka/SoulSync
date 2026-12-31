import { useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { ChatUserCard as CardData } from '../-chat.api';

import { chatApi, type ChatApi } from '../-chat.api';
import { inList, PEOPLE_LISTS, toggleInList, type PeopleList } from '../-chat.logic';
import { store } from '../-use-chat';
import { Avatar, DevBadge } from './chat-messages';
import { fmtBytes } from './chat-tools';

// the user card chat.js opens on a name: presence and info from slskd, our
// own download history with them, a private note, and the local lists
// (friend, block, bookmark, mute). browsing their files and an arcade
// challenge are still only on chat.js.

/** mute (ignored) is case-exact in chat.js; the others match any case */
const ANY_CASE: Record<PeopleList, boolean> = {
  friends: true,
  blocked: true,
  bookmarks: true,
  ignored: false,
};

export function readList(which: PeopleList): string[] {
  return store.list(PEOPLE_LISTS[which]);
}

/** flip a name on one list, saved where chat.js keeps it; true when it's now on */
export function flipList(which: PeopleList, name: string): boolean {
  const r = toggleInList(readList(which), name, ANY_CASE[which]);
  store.set(PEOPLE_LISTS[which], JSON.stringify(r.list));
  return r.on;
}

export function onList(which: PeopleList, name: string): boolean {
  return inList(readList(which), name, ANY_CASE[which]);
}

function rows(d: CardData | null): [string, string][] {
  if (!d) return [];
  const out: [string, string][] = [];
  const st = d.status ?? {};
  const pres =
    st.presence ??
    st.status ??
    (st.isOnline === true
      ? i18nT('chat.userCard.online', { defaultValue: 'Online' })
      : st.isOnline === false
        ? i18nT('chat.userCard.offline', { defaultValue: 'Offline' })
        : null);
  if (pres != null)
    out.push([i18nT('chat.userCard.status', { defaultValue: 'Status' }), String(pres)]);
  const info = d.info ?? {};
  if (info.description)
    out.push([
      i18nT('chat.userCard.about', { defaultValue: 'About' }),
      String(info.description).slice(0, 300),
    ]);
  if (info.uploadSlots != null)
    out.push([
      i18nT('chat.userCard.uploadSlots', { defaultValue: 'Upload slots' }),
      String(info.uploadSlots),
    ]);
  if (info.queueLength != null)
    out.push([i18nT('chat.userCard.queue', { defaultValue: 'Queue' }), String(info.queueLength)]);
  if (info.hasFreeUploadSlot != null)
    out.push([
      i18nT('chat.userCard.freeSlot', { defaultValue: 'Free slot' }),
      info.hasFreeUploadSlot
        ? i18nT('chat.userCard.yes', { defaultValue: 'yes' })
        : i18nT('chat.userCard.no', { defaultValue: 'no' }),
    ]);
  return out;
}

export function ChatUserCard({
  name,
  avatar,
  selfName,
  api = chatApi,
  onClose,
  onMessage,
  onBrowse,
  onChallenge,
  onListsChanged,
}: {
  name: string;
  /** their preset avatar, when one is known */
  avatar?: number;
  selfName: string;
  api?: Pick<ChatApi, 'user' | 'saveNote'>;
  onClose: () => void;
  onMessage: (name: string) => void;
  /** open their shares (the browse drawer) */
  onBrowse?: (name: string) => void;
  /** a private arcade table with them in the only other seat */
  onChallenge?: (name: string, variant: string) => void;
  /** a list changed: the page re-reads who's hidden, muted and a friend */
  onListsChanged: () => void;
}) {
  const { t } = useTranslation();
  const [data, setData] = useState<CardData | null>(null);
  const [failed, setFailed] = useState(false);
  const [note, setNote] = useState('');
  const [noteDirty, setNoteDirty] = useState(false);
  const [, bump] = useState(0);
  const [challenging, setChallenging] = useState(false);
  const self = !!selfName && name === selfName;

  useEffect(() => {
    let alive = true;
    setData(null);
    setFailed(false);
    api
      .user(name)
      .then((d) => {
        if (!alive) return;
        setData(d);
        setNote(typeof d.note === 'string' ? d.note : '');
        setNoteDirty(false);
      })
      .catch(() => alive && setFailed(true));
    return () => {
      alive = false;
    };
  }, [name, api]);

  const flip = (which: PeopleList) => {
    const on = flipList(which, name);
    bump((n) => n + 1);
    onListsChanged();
    const words: Record<PeopleList, [string, string]> = {
      friends: [
        i18nT('chat.userCard.toastFriendOn', { defaultValue: '{{name}} is a friend', name }),
        i18nT('chat.userCard.toastFriendOff', {
          defaultValue: "{{name}} isn't a friend any more",
          name,
        }),
      ],
      blocked: [
        i18nT('chat.userCard.toastBlocked', { defaultValue: '{{name}} is blocked', name }),
        i18nT('chat.userCard.toastUnblocked', { defaultValue: '{{name}} is unblocked', name }),
      ],
      bookmarks: [
        i18nT('chat.userCard.toastBookmarked', { defaultValue: '{{name}} bookmarked', name }),
        i18nT('chat.userCard.toastUnbookmarked', { defaultValue: '{{name}} unbookmarked', name }),
      ],
      ignored: [
        i18nT('chat.userCard.toastMuted', { defaultValue: '{{name}} is muted', name }),
        i18nT('chat.userCard.toastUnmuted', { defaultValue: '{{name}} is unmuted', name }),
      ],
    };
    (globalThis as { showToast?: (m: string, t?: string) => void }).showToast?.(
      words[which][on ? 0 : 1],
      'success',
    );
  };

  const saveNote = () => {
    api
      .saveNote(name, note)
      .then(() => {
        setNoteDirty(false);
        (globalThis as { showToast?: (m: string, t?: string) => void }).showToast?.(
          t('chat.userCard.toastNoteSaved', { defaultValue: 'Note saved' }),
          'success',
        );
      })
      .catch(() =>
        (globalThis as { showToast?: (m: string, t?: string) => void }).showToast?.(
          t('chat.api.saveNoteFailed', { defaultValue: 'Could not save note' }),
          'error',
        ),
      );
  };

  const info = rows(data);
  const hist = data?.history;
  const friend = onList('friends', name);
  return (
    <div
      className="chat-settings-overlay"
      role="dialog"
      aria-modal="true"
      aria-label={t('chat.userCard.dialogAria', { defaultValue: "{{name}}'s card", name })}
      onClick={(e) => e.target === e.currentTarget && onClose()}
      onKeyDown={(e) => e.key === 'Escape' && onClose()}
    >
      <div className="chat-settings-modal chat-user-card">
        <div className="chat-card-head">
          <Avatar user={name} av={avatar} />
          <span className="chat-card-name">{name}</span>
          <DevBadge name={name} mod="lg" />
          {friend ? (
            <span className="chat-friend-badge">
              {t('chat.userCard.friendBadge', { defaultValue: '⭐ Friend' })}
            </span>
          ) : null}
        </div>
        <div className="chat-card-info">
          {!data && !failed ? (
            <div className="chat-card-row">
              {t('chat.userCard.loading', { defaultValue: 'Loading…' })}
            </div>
          ) : null}
          {data || failed ? (
            info.length ? (
              info.map(([k, v]) => (
                <div key={k} className="chat-card-row">
                  <span>{k}</span>
                  <b>{v}</b>
                </div>
              ))
            ) : (
              <div className="chat-card-row chat-card-none">
                {t('chat.api.userInfoFailed', { defaultValue: 'No info available' })}
              </div>
            )
          ) : null}
          {hist && hist.downloads > 0 ? (
            <div className="chat-card-hist">
              <div className="chat-card-row">
                <span>{t('chat.userCard.downloads', { defaultValue: 'Downloads from them' })}</span>
                <b>{hist.downloads}</b>
              </div>
              {hist.success_rate != null ? (
                <div className="chat-card-row">
                  <span>{t('chat.userCard.successRate', { defaultValue: 'Success rate' })}</span>
                  <b>{hist.success_rate}%</b>
                </div>
              ) : null}
              {hist.total_bytes ? (
                <div className="chat-card-row">
                  <span>{t('chat.userCard.dataPulled', { defaultValue: 'Data pulled' })}</span>
                  <b>{fmtBytes(hist.total_bytes)}</b>
                </div>
              ) : null}
              {hist.last_download ? (
                <div className="chat-card-row">
                  <span>{t('chat.userCard.lastDownload', { defaultValue: 'Last download' })}</span>
                  <b>{String(hist.last_download).slice(0, 16)}</b>
                </div>
              ) : null}
            </div>
          ) : null}
          {data?.note_editable ? (
            <div className="chat-card-note">
              <textarea
                className="chat-card-note-input"
                placeholder={t('chat.userCard.notePlaceholder', {
                  defaultValue: 'Private note about {{name}}…',
                  name,
                })}
                aria-label={t('chat.userCard.noteAria', {
                  defaultValue: 'Private note about {{name}}',
                  name,
                })}
                maxLength={2000}
                rows={2}
                value={note}
                onChange={(e) => {
                  setNote(e.target.value);
                  setNoteDirty(true);
                }}
              />
              {noteDirty ? (
                <button
                  type="button"
                  className="chat-fmt-btn chat-card-note-save"
                  onClick={saveNote}
                >
                  {t('chat.userCard.saveNote', { defaultValue: 'Save note' })}
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
        <div className="chat-settings-actions">
          <button type="button" className="modal-button modal-button--secondary" onClick={onClose}>
            {t('chat.userCard.close', { defaultValue: 'Close' })}
          </button>
          {!self ? (
            <>
              <button
                type="button"
                className="modal-button modal-button--secondary"
                onClick={() => flip('friends')}
              >
                {friend
                  ? t('chat.userCard.removeFriend', { defaultValue: '⭐ Remove Friend' })
                  : t('chat.userCard.addFriend', { defaultValue: '⭐ Add Friend' })}
              </button>
              <button
                type="button"
                className="modal-button modal-button--secondary"
                onClick={() => flip('blocked')}
              >
                {onList('blocked', name)
                  ? t('chat.userCard.unblock', { defaultValue: 'Unblock' })
                  : t('chat.userCard.block', { defaultValue: '🚫 Block' })}
              </button>
              <button
                type="button"
                className="modal-button modal-button--secondary"
                title={
                  onList('ignored', name)
                    ? t('chat.userCard.unmuteTitle', { defaultValue: 'Show their messages again' })
                    : t('chat.userCard.muteTitle', {
                        defaultValue: 'Hide their messages (this browser only)',
                      })
                }
                onClick={() => flip('ignored')}
              >
                {onList('ignored', name)
                  ? t('chat.userCard.unmute', { defaultValue: 'Unmute' })
                  : t('chat.userCard.mute', { defaultValue: 'Mute' })}
              </button>
            </>
          ) : null}
          <button
            type="button"
            className="modal-button modal-button--secondary"
            onClick={() => flip('bookmarks')}
          >
            {onList('bookmarks', name)
              ? t('chat.userCard.bookmarked', { defaultValue: '★ Bookmarked' })
              : t('chat.userCard.bookmark', { defaultValue: '⭐ Bookmark' })}
          </button>
          {!self && onBrowse ? (
            <button
              type="button"
              className="modal-button modal-button--secondary"
              onClick={() => onBrowse(name)}
            >
              {t('chat.userCard.browse', { defaultValue: '📁 Browse shares' })}
            </button>
          ) : null}
          {!self && onChallenge ? (
            <button
              type="button"
              className="modal-button modal-button--secondary"
              title={t('chat.userCard.challengeTitle', {
                defaultValue: 'Invite them to a private Arcade game',
              })}
              aria-expanded={challenging}
              onClick={() => setChallenging((v) => !v)}
            >
              {t('chat.userCard.challenge', { defaultValue: '⚔ Challenge' })}
            </button>
          ) : null}
          {!self ? (
            <button
              type="button"
              className="modal-button modal-button--primary"
              autoFocus
              onClick={() => onMessage(name)}
            >
              {t('chat.userCard.message', { defaultValue: 'Message' })}
            </button>
          ) : null}
        </div>
        {challenging && onChallenge ? (
          <div className="chat-card-challenge">
            <span className="chat-card-challenge-label">
              {t('chat.userCard.gamePick', {
                defaultValue: 'Pick the game: only they can take the seat',
              })}
            </span>
            <div className="chat-card-challenge-btns">
              {(
                [
                  ['chess', t('chat.userCard.gameChess', { defaultValue: '♟ Chess' })],
                  ['connect4', t('chat.userCard.gameConnect4', { defaultValue: '🔴 Connect 4' })],
                  [
                    'battleship',
                    t('chat.userCard.gameBattleship', { defaultValue: '🚢 Battleship' }),
                  ],
                  ['othello', t('chat.userCard.gameOthello', { defaultValue: '⚫ Othello' })],
                  ['gomoku', t('chat.userCard.gameGomoku', { defaultValue: '⚪ Gomoku' })],
                ] as const
              ).map(([v, label]) => (
                <button
                  key={v}
                  type="button"
                  className="chat-arc-btn"
                  onClick={() => onChallenge(name, v)}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>
        ) : null}
      </div>
    </div>
  );
}
