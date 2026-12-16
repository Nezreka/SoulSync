import { useEffect, useState } from 'react';

import type { ChatUserCard as CardData } from '../-chat.api';

import { chatApi, type ChatApi } from '../-chat.api';
import { inList, nameHue, PEOPLE_LISTS, toggleInList, type PeopleList } from '../-chat.logic';
import { store } from '../-use-chat';
import { DevBadge } from './chat-messages';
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
    (st.isOnline === true ? 'Online' : st.isOnline === false ? 'Offline' : null);
  if (pres != null) out.push(['Status', String(pres)]);
  const info = d.info ?? {};
  if (info.description) out.push(['About', String(info.description).slice(0, 300)]);
  if (info.uploadSlots != null) out.push(['Upload slots', String(info.uploadSlots)]);
  if (info.queueLength != null) out.push(['Queue', String(info.queueLength)]);
  if (info.hasFreeUploadSlot != null)
    out.push(['Free slot', info.hasFreeUploadSlot ? 'yes' : 'no']);
  return out;
}

export function ChatUserCard({
  name,
  selfName,
  api = chatApi,
  onClose,
  onMessage,
  onBrowse,
  onChallenge,
  onListsChanged,
}: {
  name: string;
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
      friends: [`${name} is a friend`, `${name} isn't a friend any more`],
      blocked: [`${name} is blocked`, `${name} is unblocked`],
      bookmarks: [`${name} bookmarked`, `${name} unbookmarked`],
      ignored: [`${name} is muted`, `${name} is unmuted`],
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
          'Note saved',
          'success',
        );
      })
      .catch(() =>
        (globalThis as { showToast?: (m: string, t?: string) => void }).showToast?.(
          'Could not save note',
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
      aria-label={`${name}'s card`}
      onClick={(e) => e.target === e.currentTarget && onClose()}
      onKeyDown={(e) => e.key === 'Escape' && onClose()}
    >
      <div className="chat-settings-modal chat-user-card">
        <div className="chat-card-head">
          <span
            className="chat-avatar"
            style={{ background: `hsl(${nameHue(name)},52%,40%)` }}
            aria-hidden="true"
          >
            {name.charAt(0).toUpperCase()}
          </span>
          <span className="chat-card-name">{name}</span>
          <DevBadge name={name} mod="lg" />
          {friend ? <span className="chat-friend-badge">⭐ Friend</span> : null}
        </div>
        <div className="chat-card-info">
          {!data && !failed ? <div className="chat-card-row">Loading…</div> : null}
          {data || failed ? (
            info.length ? (
              info.map(([k, v]) => (
                <div key={k} className="chat-card-row">
                  <span>{k}</span>
                  <b>{v}</b>
                </div>
              ))
            ) : (
              <div className="chat-card-row chat-card-none">No info available</div>
            )
          ) : null}
          {hist && hist.downloads > 0 ? (
            <div className="chat-card-hist">
              <div className="chat-card-row">
                <span>Downloads from them</span>
                <b>{hist.downloads}</b>
              </div>
              {hist.success_rate != null ? (
                <div className="chat-card-row">
                  <span>Success rate</span>
                  <b>{hist.success_rate}%</b>
                </div>
              ) : null}
              {hist.total_bytes ? (
                <div className="chat-card-row">
                  <span>Data pulled</span>
                  <b>{fmtBytes(hist.total_bytes)}</b>
                </div>
              ) : null}
              {hist.last_download ? (
                <div className="chat-card-row">
                  <span>Last download</span>
                  <b>{String(hist.last_download).slice(0, 16)}</b>
                </div>
              ) : null}
            </div>
          ) : null}
          {data?.note_editable ? (
            <div className="chat-card-note">
              <textarea
                className="chat-card-note-input"
                placeholder={`Private note about ${name}…`}
                aria-label={`Private note about ${name}`}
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
                  Save note
                </button>
              ) : null}
            </div>
          ) : null}
        </div>
        <div className="chat-settings-actions">
          <button type="button" className="modal-button modal-button--secondary" onClick={onClose}>
            Close
          </button>
          {!self ? (
            <>
              <button
                type="button"
                className="modal-button modal-button--secondary"
                onClick={() => flip('friends')}
              >
                {friend ? '⭐ Remove Friend' : '⭐ Add Friend'}
              </button>
              <button
                type="button"
                className="modal-button modal-button--secondary"
                onClick={() => flip('blocked')}
              >
                {onList('blocked', name) ? 'Unblock' : '🚫 Block'}
              </button>
              <button
                type="button"
                className="modal-button modal-button--secondary"
                title={
                  onList('ignored', name)
                    ? 'Show their messages again'
                    : 'Hide their messages (this browser only)'
                }
                onClick={() => flip('ignored')}
              >
                {onList('ignored', name) ? 'Unmute' : 'Mute'}
              </button>
            </>
          ) : null}
          <button
            type="button"
            className="modal-button modal-button--secondary"
            onClick={() => flip('bookmarks')}
          >
            {onList('bookmarks', name) ? '★ Bookmarked' : '⭐ Bookmark'}
          </button>
          {!self && onBrowse ? (
            <button
              type="button"
              className="modal-button modal-button--secondary"
              onClick={() => onBrowse(name)}
            >
              📁 Browse shares
            </button>
          ) : null}
          {!self && onChallenge ? (
            <button
              type="button"
              className="modal-button modal-button--secondary"
              title="Invite them to a private Arcade game"
              aria-expanded={challenging}
              onClick={() => setChallenging((v) => !v)}
            >
              ⚔ Challenge
            </button>
          ) : null}
          {!self ? (
            <button
              type="button"
              className="modal-button modal-button--primary"
              autoFocus
              onClick={() => onMessage(name)}
            >
              Message
            </button>
          ) : null}
        </div>
        {challenging && onChallenge ? (
          <div className="chat-card-challenge">
            <span className="chat-card-challenge-label">
              Pick the game: only they can take the seat
            </span>
            <div className="chat-card-challenge-btns">
              {(
                [
                  ['chess', '♟ Chess'],
                  ['connect4', '🔴 Connect 4'],
                  ['battleship', '🚢 Battleship'],
                  ['othello', '⚫ Othello'],
                  ['gomoku', '⚪ Gomoku'],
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
