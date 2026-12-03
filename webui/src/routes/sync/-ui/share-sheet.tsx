/**
 * who has a playlist (core/playlists/collab.py).
 *
 * the owner adds people from this server as editors (add, remove and reorder
 * songs) or viewers (play only), changes their role, or takes them off. a
 * member sees who's on it and can leave. the last few changes sit at the
 * bottom ("Sam added 3 songs"). same sheet as the playlist's Settings.
 */

import { useCallback, useEffect, useState } from 'react';

import { timeAgo } from '../-sync.mirrored';
import { Face } from '../../../features/playlists/faces';
import {
  addPlaylistMember,
  fetchPlaylistSharing,
  removePlaylistMember,
  setPlaylistMemberRole,
  type PlaylistSharing,
} from '../../../features/playlists/user-playlists';
import styles from './playlists.module.css';
import own from './share-sheet.module.css';

type MemberRole = 'editor' | 'viewer';

const ROLE_WORDS: Record<MemberRole, string> = {
  editor: 'Can edit',
  viewer: 'Can play',
};

export interface ShareSheetProps {
  playlistId: number;
  name: string;
  onClose: () => void;
  /** something changed: the playlist reloads. left: you're not on it anymore */
  onChanged: (left?: boolean) => void;
}

export function ShareSheet({ playlistId, name, onClose, onChanged }: ShareSheetProps) {
  const [data, setData] = useState<PlaylistSharing | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [pick, setPick] = useState('');
  const [typed, setTyped] = useState('');
  const [role, setRole] = useState<MemberRole>('editor');

  useEffect(() => {
    let live = true;
    fetchPlaylistSharing(playlistId)
      .then((got) => {
        if (live) setData(got);
      })
      .catch((err: unknown) => {
        if (live) setError(err instanceof Error ? err.message : 'Could not load who has it');
      });
    return () => {
      live = false;
    };
  }, [playlistId]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === 'Escape') onClose();
    };
    document.addEventListener('keydown', onKey);
    return () => document.removeEventListener('keydown', onKey);
  }, [onClose]);

  const run = useCallback(
    async (change: () => Promise<PlaylistSharing>) => {
      setBusy(true);
      setError(null);
      try {
        setData(await change());
        onChanged();
      } catch (err) {
        setError(err instanceof Error ? err.message : 'That did not work');
      } finally {
        setBusy(false);
      }
    },
    [onChanged],
  );

  const isOwner = data?.role === 'owner';
  const listed = data?.lists_profiles !== false;
  const candidates = data?.candidates ?? [];

  const add = () => {
    if (listed) {
      const id = Number(pick);
      if (!id) return;
      void run(() => addPlaylistMember(playlistId, { profile_id: id }, role)).then(() =>
        setPick(''),
      );
    } else {
      const who = typed.trim();
      if (!who) return;
      void run(() => addPlaylistMember(playlistId, { name: who }, role)).then(() => setTyped(''));
    }
  };

  const leave = async () => {
    if (!data?.me) return;
    const ok = window.showConfirmDialog
      ? await window.showConfirmDialog({
          title: `Leave ${name}?`,
          message: `It goes from your playlists. ${data.owner.name ?? 'The owner'} can add you again.`,
          confirmText: 'Leave',
          destructive: true,
        })
      : window.confirm(`Leave ${name}?`);
    if (!ok) return;
    setBusy(true);
    try {
      await removePlaylistMember(playlistId, data.me);
      onChanged(true);
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not leave');
      setBusy(false);
    }
  };

  const takeOff = async (memberId: number, memberName: string) => {
    const ok = window.showConfirmDialog
      ? await window.showConfirmDialog({
          title: `Take ${memberName} off?`,
          message: `${memberName} won't see ${name} anymore. Songs they added stay.`,
          confirmText: 'Take off',
          destructive: true,
        })
      : window.confirm(`Take ${memberName} off?`);
    if (ok) void run(() => removePlaylistMember(playlistId, memberId));
  };

  return (
    <>
      <button
        type="button"
        className={styles.scrim}
        aria-label="Close sharing"
        tabIndex={-1}
        onClick={onClose}
      />
      <div
        className={`playlist-share-sheet ${styles.sheet}`}
        role="dialog"
        aria-modal="true"
        aria-label={`Who has ${name}`}
      >
        <div className={styles.sheetHead}>
          <div>
            <h2 className={styles.sheetTitle}>{isOwner ? 'Share' : 'Shared playlist'}</h2>
            <p className={styles.sheetSub}>{name}</p>
          </div>
          <button type="button" className={styles.done} onClick={onClose}>
            Done
          </button>
        </div>

        {error ? (
          <p className={own.error} role="alert">
            {error}
          </p>
        ) : null}
        {!data && !error ? <p className={own.note}>Loading…</p> : null}

        {data?.refusal ? <p className={own.note}>{data.refusal}</p> : null}

        {data && !data.refusal ? (
          <>
            <div className={styles.groupLabel}>People</div>
            <div className={styles.group}>
              <div className={styles.row}>
                <span className={own.person}>
                  <Face face={data.owner} size={32} />
                  <span className={`${styles.rowText} ${own.stacked}`}>
                    <span className={styles.rowTitle}>
                      {data.owner.name ?? 'Someone'}
                      {data.me === data.owner.id ? ' (you)' : ''}
                    </span>
                    <span className={styles.rowDesc}>Owner</span>
                  </span>
                </span>
              </div>
              {data.members.map((m) => (
                <div className={styles.row} key={m.id}>
                  <span className={own.person}>
                    <Face face={m} size={32} />
                    <span className={`${styles.rowText} ${own.stacked}`}>
                      <span className={styles.rowTitle}>
                        {m.name}
                        {data.me === m.id ? ' (you)' : ''}
                      </span>
                      {isOwner ? null : (
                        <span className={styles.rowDesc}>{ROLE_WORDS[m.role]}</span>
                      )}
                    </span>
                  </span>
                  {isOwner ? (
                    <span className={own.actions}>
                      <select
                        className={`${styles.field} ${own.roleField}`}
                        aria-label={`What ${m.name ?? 'they'} can do`}
                        value={m.role}
                        disabled={busy}
                        onChange={(e) =>
                          void run(() =>
                            setPlaylistMemberRole(playlistId, m.id, e.target.value as MemberRole),
                          )
                        }
                      >
                        <option value="editor">{ROLE_WORDS.editor}</option>
                        <option value="viewer">{ROLE_WORDS.viewer}</option>
                      </select>
                      <button
                        type="button"
                        className={`${styles.link} ${styles.linkQuiet}`}
                        disabled={busy}
                        onClick={() => void takeOff(m.id, m.name ?? 'them')}
                      >
                        Remove
                      </button>
                    </span>
                  ) : data.me === m.id ? (
                    <button
                      type="button"
                      className={`${styles.link} ${styles.linkDanger}`}
                      disabled={busy}
                      onClick={() => void leave()}
                    >
                      Leave
                    </button>
                  ) : null}
                </div>
              ))}
            </div>

            {isOwner ? (
              <>
                <div className={styles.groupLabel}>Add someone</div>
                <div className={styles.group}>
                  <div className={styles.row}>
                    {listed ? (
                      candidates.length ? (
                        <select
                          className={`${styles.field} ${own.grow}`}
                          aria-label="Profile to add"
                          value={pick}
                          disabled={busy}
                          onChange={(e) => setPick(e.target.value)}
                        >
                          <option value="">Pick a profile</option>
                          {candidates.map((c) => (
                            <option key={c.id} value={c.id}>
                              {c.name}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <span className={styles.rowDesc}>Everyone here already has it</span>
                      )
                    ) : (
                      <input
                        className={`${styles.field} ${own.grow}`}
                        aria-label="Profile name"
                        placeholder="Their profile name"
                        value={typed}
                        disabled={busy}
                        onChange={(e) => setTyped(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === 'Enter') add();
                        }}
                      />
                    )}
                    {listed && !candidates.length ? null : (
                      <span className={own.actions}>
                        <select
                          className={`${styles.field} ${own.roleField}`}
                          aria-label="What they can do"
                          value={role}
                          disabled={busy}
                          onChange={(e) => setRole(e.target.value as MemberRole)}
                        >
                          <option value="editor">{ROLE_WORDS.editor}</option>
                          <option value="viewer">{ROLE_WORDS.viewer}</option>
                        </select>
                        <button
                          type="button"
                          className={styles.link}
                          disabled={busy || (listed ? !pick : !typed.trim())}
                          onClick={add}
                        >
                          Add
                        </button>
                      </span>
                    )}
                  </div>
                </div>
                <p className={own.note}>
                  Editors add, remove and reorder songs. Everyone on it can play it and make their
                  own copy. Only you can rename, sync or delete it.
                </p>
              </>
            ) : null}

            {data.activity.length ? (
              <>
                <div className={styles.groupLabel}>Lately</div>
                <ul className={own.activity}>
                  {data.activity.map((a, i) => (
                    <li key={`${a.at}-${i}`} className={own.line}>
                      <Face face={a.actor_face ?? { id: 0, name: a.actor }} size={20} />
                      <span>{a.text}</span>
                      <span className={own.when}>{timeAgo(a.at, Date.now())}</span>
                    </li>
                  ))}
                </ul>
              </>
            ) : null}
          </>
        ) : null}
      </div>
    </>
  );
}
