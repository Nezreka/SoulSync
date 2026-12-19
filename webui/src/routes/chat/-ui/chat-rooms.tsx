/**
 * browse Soulseek rooms (chat.js's rooms modal, same classes): every public
 * room with how many are in it, filtered as you type; join one (the admin;
 * the app is one shared Soulseek account) and it opens.
 */
import { useEffect, useState } from 'react';

import { chatApi, type ChatApi } from '../-chat.api';
import { roomsMatching, type AvailableRoom } from '../-chat.side';

function toast(message: string, type: 'success' | 'error' = 'success') {
  (globalThis as { showToast?: (m: string, t?: string) => void }).showToast?.(message, type);
}

export function ChatRoomBrowser({
  api = chatApi,
  canManage,
  onJoin,
  onClose,
}: {
  api?: Pick<ChatApi, 'roomsAvailable'>;
  canManage: boolean;
  /** join and open it; rejects with the reason when it can't */
  onJoin: (name: string) => Promise<void>;
  onClose: () => void;
}) {
  const [all, setAll] = useState<{ rooms: AvailableRoom[]; joined: string[] } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [filter, setFilter] = useState('');
  const [joining, setJoining] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    api
      .roomsAvailable()
      .then((r) => alive && setAll({ rooms: r.rooms ?? [], joined: r.joined ?? [] }))
      .catch(
        (e: unknown) => alive && setError(e instanceof Error ? e.message : 'Room list unavailable'),
      );
    return () => {
      alive = false;
    };
  }, [api]);

  const shown = all ? roomsMatching(all.rooms, filter) : [];
  const join = (name: string) => {
    setJoining(name);
    onJoin(name)
      .then(() => {
        toast(`Joined # ${name}`);
        onClose();
      })
      .catch((e: unknown) => {
        toast(e instanceof Error ? e.message : 'Could not join', 'error');
        setJoining(null);
      });
  };

  return (
    <div
      className="chat-settings-overlay"
      onClick={(e) => e.target === e.currentTarget && onClose()}
    >
      <div
        className="chat-settings-modal chat-rooms-modal"
        role="dialog"
        aria-modal="true"
        aria-label="Browse Soulseek rooms"
        onKeyDown={(e) => e.key === 'Escape' && onClose()}
      >
        <h3 className="chat-settings-title">Browse Soulseek Rooms</h3>
        <input
          className="chat-input"
          type="text"
          placeholder="Search rooms…"
          aria-label="Search rooms"
          autoComplete="off"
          autoFocus
          value={filter}
          onChange={(e) => setFilter(e.target.value)}
        />
        <div className="chat-rooms-list">
          {error ? (
            <div className="chat-gif-hint">{error}</div>
          ) : !all ? (
            <div className="chat-gif-hint">Loading rooms…</div>
          ) : !shown.length ? (
            <div className="chat-gif-hint">No rooms match</div>
          ) : (
            shown.map((r) => (
              <div className="chat-room-row" key={r.name}>
                <span className="chat-room-name" title={r.name}>
                  # {r.name}
                </span>
                <span className="chat-room-count">{r.users} online</span>
                {all.joined.includes(r.name) ? (
                  <span className="chat-room-joined">joined</span>
                ) : canManage ? (
                  <button
                    type="button"
                    className="chat-room-join"
                    disabled={joining !== null}
                    aria-label={`Join ${r.name}`}
                    onClick={() => join(r.name)}
                  >
                    {joining === r.name ? 'Joining…' : 'Join'}
                  </button>
                ) : null}
              </div>
            ))
          )}
        </div>
        <div className="chat-settings-actions">
          <button type="button" className="modal-button modal-button--secondary" onClick={onClose}>
            Close
          </button>
        </div>
      </div>
    </div>
  );
}
