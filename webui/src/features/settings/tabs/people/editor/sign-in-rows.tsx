/**
 * two account rows in the person editor: the auth proxy username that signs
 * in as this profile (core/security/proxy_signin.py), and the api keys this
 * profile made for itself (core/security/profile_keys.py), which an admin
 * can revoke. linking a proxy name asks the admin to confirm it's them (the
 * shell's step-up wrapper does that and retries).
 */

import { useEffect, useState } from 'react';

import styles from './person-editor.module.css';

type Key = {
  id: string;
  label: string;
  key_prefix: string;
  scope: string;
  last_used_at?: string | null;
};

const say = (message: string, kind: string) =>
  (window as unknown as { showToast?: (m: string, k: string) => void }).showToast?.(message, kind);

export function ProxyUserRow({ profileId }: { profileId: number }) {
  const [saved, setSaved] = useState<string | null>(null);
  const [draft, setDraft] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    fetch(`/api/profiles/${profileId}/proxy-user`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { user?: string | null } | null) => {
        if (!live) return;
        setSaved(d?.user ?? null);
        setDraft(d?.user ?? '');
      })
      .catch(() => {
        /* the row still works, it just starts empty */
      });
    return () => {
      live = false;
    };
  }, [profileId]);

  async function save() {
    setBusy(true);
    try {
      const r = await fetch(`/api/profiles/${profileId}/proxy-user`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ user: draft.trim() || null }),
      });
      const d = (await r.json().catch(() => ({}))) as {
        user?: string | null;
        error?: string;
        message?: string;
      };
      if (r.ok) {
        setSaved(d.user ?? null);
        say(d.user ? 'Linked' : 'Unlinked', 'success');
      } else {
        say(d.message || d.error || "Couldn't save the link", 'error');
      }
    } finally {
      setBusy(false);
    }
  }

  const changed = draft.trim() !== (saved ?? '');
  return (
    <div className={styles.row}>
      <div className={styles.rowText}>
        <div className={styles.rowTitle} id={`pe-proxy-${profileId}`}>
          Auth proxy username
        </div>
        <div className={styles.rowDesc}>
          {saved
            ? `Your auth proxy signs ${saved} straight in as this profile.`
            : 'Not linked. When your auth proxy sends this name, it signs straight in here.'}
        </div>
      </div>
      <div className={styles.rowCtl}>
        <input
          className={styles.select}
          aria-labelledby={`pe-proxy-${profileId}`}
          autoComplete="off"
          value={draft}
          placeholder="Proxy username"
          onChange={(e) => setDraft(e.target.value)}
        />
        <button
          type="button"
          className={styles.btnSecondary}
          disabled={!changed || busy}
          onClick={() => void save()}
        >
          {draft.trim() ? 'Link' : 'Unlink'}
        </button>
      </div>
    </div>
  );
}

export function ProfileKeysRow({ profileId }: { profileId: number }) {
  const [keys, setKeys] = useState<Key[] | null>(null);
  const load = () =>
    fetch(`/api/profiles/${profileId}/api-keys`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d: { keys?: Key[] } | null) => setKeys(d?.keys ?? []))
      .catch(() => setKeys([]));
  useEffect(() => {
    void load();
  }, [profileId]); // eslint-disable-line react-hooks/exhaustive-deps

  async function revoke(k: Key) {
    const w = window as unknown as {
      showConfirmDialog?: (o: Record<string, unknown>) => Promise<boolean>;
    };
    const ok = w.showConfirmDialog
      ? await w.showConfirmDialog({
          title: `Revoke ${k.label || 'this key'}?`,
          message: 'Anything using it stops working right away.',
          confirmText: 'Revoke',
          destructive: true,
        })
      : true;
    if (!ok) return;
    const r = await fetch(`/api/profiles/${profileId}/api-keys/${encodeURIComponent(k.id)}`, {
      method: 'DELETE',
    });
    if (r.ok) say('Key revoked', 'success');
    else say("Couldn't revoke the key", 'error');
    void load();
  }

  if (!keys || !keys.length) return null;
  return (
    <>
      {keys.map((k) => (
        <div className={styles.row} key={k.id}>
          <div className={styles.rowText}>
            <div className={styles.rowTitle}>API key: {k.label || k.key_prefix}</div>
            <div className={styles.rowDesc}>
              {k.scope} · {k.key_prefix}… ·{' '}
              {k.last_used_at ? `used ${String(k.last_used_at).slice(0, 10)}` : 'never used'}
            </div>
          </div>
          <div className={styles.rowCtl}>
            <button type="button" className={styles.btnSecondary} onClick={() => void revoke(k)}>
              Revoke
            </button>
          </div>
        </div>
      ))}
    </>
  );
}

type Personal = {
  mode: 'personal' | 'all';
  tracks: number;
  by_reason: Record<string, number>;
  played_days: number;
};

const REASONS: Record<string, string> = {
  acquired: 'asked for',
  liked: 'liked',
  playlist: 'in playlists',
  played: 'played lately',
};

/** what a profile on the shared library sees (#2652): every track, or
 *  only its own (asked for, liked, in its playlists, played lately). the
 *  files stay one pool; this is what the profile is shown */
export function PersonalLibraryRow({ profileId }: { profileId: number }) {
  const [data, setData] = useState<Personal | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let live = true;
    fetch(`/api/profiles/${profileId}/personal-library`)
      .then((r) => (r.ok ? r.json() : null))
      .then((d: Personal | null) => live && setData(d))
      .catch(() => {
        /* the row still offers the switch */
      });
    return () => {
      live = false;
    };
  }, [profileId]);

  async function setMode(mode: 'personal' | 'all') {
    setBusy(true);
    try {
      const r = await fetch(`/api/profiles/${profileId}/personal-library`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ mode }),
      });
      const d = (await r.json().catch(() => ({}))) as Personal & { error?: string };
      if (r.ok) {
        setData(d);
        say(
          mode === 'personal'
            ? 'They now see only their own music. Their set fills in within a minute.'
            : 'They see the whole shared library again.',
          'success',
        );
      } else {
        say(d.error || "Couldn't save that", 'error');
      }
    } finally {
      setBusy(false);
    }
  }

  const reasons = data
    ? Object.entries(data.by_reason)
        .map(([k, n]) => `${n} ${REASONS[k] ?? k}`)
        .join(', ')
    : '';
  return (
    <div className={styles.row}>
      <div className={styles.rowText}>
        <div className={styles.rowTitle} id={`pe-personal-${profileId}`}>
          What they see
        </div>
        <div className={styles.rowDesc}>
          {data?.mode === 'personal'
            ? `Only their own music: ${data.tracks.toLocaleString()} songs${reasons ? ` (${reasons})` : ''}. What they asked for, liked, keep in playlists or played in the last ${data.played_days} days. Files stay shared.`
            : 'The whole shared library.'}
        </div>
      </div>
      <div className={styles.rowCtl}>
        <select
          className={styles.select}
          aria-labelledby={`pe-personal-${profileId}`}
          value={data?.mode ?? 'all'}
          disabled={busy}
          onChange={(e) => void setMode(e.target.value as 'personal' | 'all')}
        >
          <option value="all">Whole library</option>
          <option value="personal">Only their own music</option>
        </select>
      </div>
    </div>
  );
}
