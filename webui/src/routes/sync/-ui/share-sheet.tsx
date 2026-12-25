/**
 * who has a playlist (core/playlists/collab.py).
 *
 * the owner adds people from this server as editors (add, remove and reorder
 * songs) or viewers (play only), changes their role, or takes them off. a
 * member sees who's on it and can leave. the last few changes sit at the
 * bottom ("Sam added 3 songs"). same sheet as the playlist's Settings.
 */

import { useCallback, useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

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

const ROLE_WORDS: Record<MemberRole, () => string> = {
  editor: () => i18nT('sync.playlist.roleEditor', { defaultValue: 'Can edit' }),
  viewer: () => i18nT('sync.playlist.roleViewer', { defaultValue: 'Can play' }),
};

export interface ShareSheetProps {
  playlistId: number;
  name: string;
  onClose: () => void;
  /** something changed: the playlist reloads. left: you're not on it anymore */
  onChanged: (left?: boolean) => void;
}

export function ShareSheet({ playlistId, name, onClose, onChanged }: ShareSheetProps) {
  const { t } = useTranslation();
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
        if (live)
          setError(
            err instanceof Error
              ? err.message
              : i18nT('sync.playlist.couldNotLoadSharing', {
                  defaultValue: 'Could not load who has it',
                }),
          );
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
        setError(
          err instanceof Error
            ? err.message
            : t('sync.playlist.thatDidNotWork', { defaultValue: 'That did not work' }),
        );
      } finally {
        setBusy(false);
      }
    },
    [onChanged, t],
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
          title: t('sync.playlist.leaveConfirmTitle', {
            defaultValue: 'Leave {{name}}?',
            name,
          }),
          message: t('sync.playlist.leaveConfirmMessage', {
            defaultValue: 'It goes from your playlists. {{owner}} can add you again.',
            owner: data.owner.name ?? t('sync.playlist.theOwner', { defaultValue: 'The owner' }),
          }),
          confirmText: t('sync.playlist.leave', { defaultValue: 'Leave' }),
          destructive: true,
        })
      : window.confirm(
          t('sync.playlist.leaveConfirmTitle', {
            defaultValue: 'Leave {{name}}?',
            name,
          }),
        );
    if (!ok) return;
    setBusy(true);
    try {
      await removePlaylistMember(playlistId, data.me);
      onChanged(true);
      onClose();
    } catch (err) {
      setError(
        err instanceof Error
          ? err.message
          : t('sync.playlist.couldNotLeave', { defaultValue: 'Could not leave' }),
      );
      setBusy(false);
    }
  };

  const takeOff = async (memberId: number, memberName: string) => {
    const ok = window.showConfirmDialog
      ? await window.showConfirmDialog({
          title: t('sync.playlist.takeOffConfirmTitle', {
            defaultValue: 'Take {{member}} off?',
            member: memberName,
          }),
          message: t('sync.playlist.takeOffConfirmMessage', {
            defaultValue: "{{member}} won't see {{name}} anymore. Songs they added stay.",
            member: memberName,
            name,
          }),
          confirmText: t('sync.playlist.takeOff', { defaultValue: 'Take off' }),
          destructive: true,
        })
      : window.confirm(
          t('sync.playlist.takeOffConfirmTitle', {
            defaultValue: 'Take {{member}} off?',
            member: memberName,
          }),
        );
    if (ok) void run(() => removePlaylistMember(playlistId, memberId));
  };

  return (
    <>
      <button
        type="button"
        className={styles.scrim}
        aria-label={t('sync.playlist.closeSharing', { defaultValue: 'Close sharing' })}
        tabIndex={-1}
        onClick={onClose}
      />
      <div
        className={`playlist-share-sheet ${styles.sheet}`}
        role="dialog"
        aria-modal="true"
        aria-label={t('sync.playlist.whoHas', {
          defaultValue: 'Who has {{name}}',
          name,
        })}
      >
        <div className={styles.sheetHead}>
          <div>
            <h2 className={styles.sheetTitle}>
              {isOwner
                ? t('sync.playlist.share', { defaultValue: 'Share' })
                : t('sync.playlist.sharedPlaylist', { defaultValue: 'Shared playlist' })}
            </h2>
            <p className={styles.sheetSub}>{name}</p>
          </div>
          <button type="button" className={styles.done} onClick={onClose}>
            {t('sync.playlist.done', { defaultValue: 'Done' })}
          </button>
        </div>

        {error ? (
          <p className={own.error} role="alert">
            {error}
          </p>
        ) : null}
        {!data && !error ? (
          <p className={own.note}>{t('sync.playlist.loading', { defaultValue: 'Loading…' })}</p>
        ) : null}

        {data?.refusal ? <p className={own.note}>{data.refusal}</p> : null}

        {data && !data.refusal ? (
          <>
            <div className={styles.groupLabel}>
              {t('sync.playlist.people', { defaultValue: 'People' })}
            </div>
            <div className={styles.group}>
              <div className={styles.row}>
                <span className={own.person}>
                  <Face face={data.owner} size={32} />
                  <span className={`${styles.rowText} ${own.stacked}`}>
                    <span className={styles.rowTitle}>
                      {data.owner.name ?? t('sync.playlist.someone', { defaultValue: 'Someone' })}
                      {data.me === data.owner.id
                        ? t('sync.playlist.youSuffix', { defaultValue: ' (you)' })
                        : ''}
                    </span>
                    <span className={styles.rowDesc}>
                      {t('sync.playlist.owner', { defaultValue: 'Owner' })}
                    </span>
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
                        {data.me === m.id
                          ? t('sync.playlist.youSuffix', { defaultValue: ' (you)' })
                          : ''}
                      </span>
                      {isOwner ? null : (
                        <span className={styles.rowDesc}>{ROLE_WORDS[m.role]()}</span>
                      )}
                    </span>
                  </span>
                  {isOwner ? (
                    <span className={own.actions}>
                      <select
                        className={`${styles.field} ${own.roleField}`}
                        aria-label={t('sync.playlist.whatCanDoName', {
                          defaultValue: 'What {{name}} can do',
                          name: m.name ?? t('sync.playlist.they', { defaultValue: 'they' }),
                        })}
                        value={m.role}
                        disabled={busy}
                        onChange={(e) =>
                          void run(() =>
                            setPlaylistMemberRole(playlistId, m.id, e.target.value as MemberRole),
                          )
                        }
                      >
                        <option value="editor">{ROLE_WORDS.editor()}</option>
                        <option value="viewer">{ROLE_WORDS.viewer()}</option>
                      </select>
                      <button
                        type="button"
                        className={`${styles.link} ${styles.linkQuiet}`}
                        disabled={busy}
                        onClick={() =>
                          void takeOff(
                            m.id,
                            m.name ?? t('sync.playlist.them', { defaultValue: 'them' }),
                          )
                        }
                      >
                        {t('sync.playlist.remove', { defaultValue: 'Remove' })}
                      </button>
                    </span>
                  ) : data.me === m.id ? (
                    <button
                      type="button"
                      className={`${styles.link} ${styles.linkDanger}`}
                      disabled={busy}
                      onClick={() => void leave()}
                    >
                      {t('sync.playlist.leave', { defaultValue: 'Leave' })}
                    </button>
                  ) : null}
                </div>
              ))}
            </div>

            {isOwner ? (
              <>
                <div className={styles.groupLabel}>
                  {t('sync.playlist.addSomeone', { defaultValue: 'Add someone' })}
                </div>
                <div className={styles.group}>
                  <div className={styles.row}>
                    {listed ? (
                      candidates.length ? (
                        <select
                          className={`${styles.field} ${own.grow}`}
                          aria-label={t('sync.playlist.profileToAdd', {
                            defaultValue: 'Profile to add',
                          })}
                          value={pick}
                          disabled={busy}
                          onChange={(e) => setPick(e.target.value)}
                        >
                          <option value="">
                            {t('sync.playlist.pickAProfile', { defaultValue: 'Pick a profile' })}
                          </option>
                          {candidates.map((c) => (
                            <option key={c.id} value={c.id}>
                              {c.name}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <span className={styles.rowDesc}>
                          {t('sync.playlist.everyoneHasIt', {
                            defaultValue: 'Everyone here already has it',
                          })}
                        </span>
                      )
                    ) : (
                      <input
                        className={`${styles.field} ${own.grow}`}
                        aria-label={t('sync.playlist.profileName', {
                          defaultValue: 'Profile name',
                        })}
                        placeholder={t('sync.playlist.theirProfileName', {
                          defaultValue: 'Their profile name',
                        })}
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
                          aria-label={t('sync.playlist.whatTheyCanDo', {
                            defaultValue: 'What they can do',
                          })}
                          value={role}
                          disabled={busy}
                          onChange={(e) => setRole(e.target.value as MemberRole)}
                        >
                          <option value="editor">{ROLE_WORDS.editor()}</option>
                          <option value="viewer">{ROLE_WORDS.viewer()}</option>
                        </select>
                        <button
                          type="button"
                          className={styles.link}
                          disabled={busy || (listed ? !pick : !typed.trim())}
                          onClick={add}
                        >
                          {t('sync.playlist.add', { defaultValue: 'Add' })}
                        </button>
                      </span>
                    )}
                  </div>
                </div>
                <p className={own.note}>
                  {t('sync.playlist.sharingNote', {
                    defaultValue:
                      'Editors add, remove and reorder songs. Everyone on it can play it and make their own copy. Only you can rename, sync or delete it.',
                  })}
                </p>
              </>
            ) : null}

            {data.activity.length ? (
              <>
                <div className={styles.groupLabel}>
                  {t('sync.playlist.lately', { defaultValue: 'Lately' })}
                </div>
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
