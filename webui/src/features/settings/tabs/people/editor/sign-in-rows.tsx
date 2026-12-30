/**
 * two account rows in the person editor: the auth proxy username that signs
 * in as this profile (core/security/proxy_signin.py), and the api keys this
 * profile made for itself (core/security/profile_keys.py), which an admin
 * can revoke. linking a proxy name asks the admin to confirm it's them (the
 * shell's step-up wrapper does that and retries).
 */

import { useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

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
  const { t } = useTranslation();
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
        say(
          d.user
            ? t('settings.people.editor.signIn.linked', { defaultValue: 'Linked' })
            : t('settings.people.editor.signIn.unlinked', { defaultValue: 'Unlinked' }),
          'success',
        );
      } else {
        say(
          d.message ||
            d.error ||
            t('settings.people.editor.signIn.saveLinkError', {
              defaultValue: "Couldn't save the link",
            }),
          'error',
        );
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
          {t('settings.people.editor.signIn.authProxyTitle', {
            defaultValue: 'Auth proxy username',
          })}
        </div>
        <div className={styles.rowDesc}>
          {saved
            ? t('settings.people.editor.signIn.signedIn', {
                name: saved,
                defaultValue: 'Your auth proxy signs {{name}} straight in as this profile.',
              })
            : t('settings.people.editor.signIn.notLinked', {
                defaultValue:
                  'Not linked. When your auth proxy sends this name, it signs straight in here.',
              })}
        </div>
      </div>
      <div className={styles.rowCtl}>
        <input
          className={styles.select}
          aria-labelledby={`pe-proxy-${profileId}`}
          autoComplete="off"
          value={draft}
          placeholder={t('settings.people.editor.signIn.proxyUsername', {
            defaultValue: 'Proxy username',
          })}
          onChange={(e) => setDraft(e.target.value)}
        />
        <button
          type="button"
          className={styles.btnSecondary}
          disabled={!changed || busy}
          onClick={() => void save()}
        >
          {draft.trim()
            ? t('settings.people.editor.signIn.linkButton', { defaultValue: 'Link' })
            : t('settings.people.editor.signIn.unlinkButton', { defaultValue: 'Unlink' })}
        </button>
      </div>
    </div>
  );
}

export function ProfileKeysRow({ profileId }: { profileId: number }) {
  const { t } = useTranslation();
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
    const keyName =
      k.label || t('settings.people.editor.signIn.revokeThisKey', { defaultValue: 'this key' });
    const ok = w.showConfirmDialog
      ? await w.showConfirmDialog({
          title: t('settings.people.editor.signIn.revokeTitle', {
            key: keyName,
            defaultValue: 'Revoke {{key}}?',
          }),
          message: t('settings.people.editor.signIn.revokeMessage', {
            defaultValue: 'Anything using it stops working right away.',
          }),
          confirmText: t('settings.people.editor.signIn.revokeConfirm', { defaultValue: 'Revoke' }),
          destructive: true,
        })
      : true;
    if (!ok) return;
    const r = await fetch(`/api/profiles/${profileId}/api-keys/${encodeURIComponent(k.id)}`, {
      method: 'DELETE',
    });
    if (r.ok)
      say(t('settings.people.editor.signIn.revoked', { defaultValue: 'Key revoked' }), 'success');
    else
      say(
        t('settings.people.editor.signIn.revokeError', { defaultValue: "Couldn't revoke the key" }),
        'error',
      );
    void load();
  }

  if (!keys || !keys.length) return null;
  return (
    <>
      {keys.map((k) => (
        <div className={styles.row} key={k.id}>
          <div className={styles.rowText}>
            <div className={styles.rowTitle}>
              {t('settings.people.editor.signIn.apiKeyTitle', {
                name: k.label || k.key_prefix,
                defaultValue: 'API key: {{name}}',
              })}
            </div>
            <div className={styles.rowDesc}>
              {k.scope} · {k.key_prefix}… ·{' '}
              {k.last_used_at
                ? t('settings.people.editor.signIn.used', {
                    date: String(k.last_used_at).slice(0, 10),
                    defaultValue: 'used {{date}}',
                  })
                : t('settings.people.editor.signIn.neverUsed', { defaultValue: 'never used' })}
            </div>
          </div>
          <div className={styles.rowCtl}>
            <button type="button" className={styles.btnSecondary} onClick={() => void revoke(k)}>
              {t('settings.people.editor.signIn.revokeButton', { defaultValue: 'Revoke' })}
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
  get acquired() {
    return i18nT('settings.people.editor.signIn.reasonAskedFor', { defaultValue: 'asked for' });
  },
  get liked() {
    return i18nT('settings.people.editor.signIn.reasonLiked', { defaultValue: 'liked' });
  },
  get playlist() {
    return i18nT('settings.people.editor.signIn.reasonPlaylist', { defaultValue: 'in playlists' });
  },
  get played() {
    return i18nT('settings.people.editor.signIn.reasonPlayed', { defaultValue: 'played lately' });
  },
};

/** what a profile on the shared library sees (#2652): every track, or
 *  only its own (asked for, liked, in its playlists, played lately). the
 *  files stay one pool; this is what the profile is shown */
export function PersonalLibraryRow({ profileId }: { profileId: number }) {
  const { t } = useTranslation();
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
            ? t('settings.people.editor.signIn.personalToast', {
                defaultValue:
                  'They now see only their own music. Their set fills in within a minute.',
              })
            : t('settings.people.editor.signIn.allToast', {
                defaultValue: 'They see the whole shared library again.',
              }),
          'success',
        );
      } else {
        say(
          d.error ||
            t('settings.people.editor.signIn.saveError', { defaultValue: "Couldn't save that" }),
          'error',
        );
      }
    } finally {
      setBusy(false);
    }
  }

  const reasons = data
    ? Object.entries(data.by_reason)
        .map(([k, n]) => {
          const word = REASONS[k] ?? k;
          return t('settings.people.editor.signIn.reasonCount', {
            count: n,
            word,
            defaultValue: '{{count}} {{word}}',
          });
        })
        .join(', ')
    : '';
  const reasonPart = reasons
    ? t('settings.people.editor.signIn.reasonsPart', { reasons, defaultValue: ' ({{reasons}})' })
    : '';
  return (
    <div className={styles.row}>
      <div className={styles.rowText}>
        <div className={styles.rowTitle} id={`pe-personal-${profileId}`}>
          {t('settings.people.editor.signIn.whatTheySee', { defaultValue: 'What they see' })}
        </div>
        <div className={styles.rowDesc}>
          {data?.mode === 'personal'
            ? t('settings.people.editor.signIn.personalDesc', {
                tracks: data.tracks.toLocaleString(),
                reasons: reasonPart,
                days: data.played_days,
                defaultValue:
                  'Only their own music: {{tracks}} songs{{reasons}}. What they asked for, liked, keep in playlists or played in the last {{days}} days. Files stay shared.',
              })
            : t('settings.people.editor.signIn.wholeLibraryDesc', {
                defaultValue: 'The whole shared library.',
              })}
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
          <option value="all">
            {t('settings.people.editor.signIn.optionAll', { defaultValue: 'Whole library' })}
          </option>
          <option value="personal">
            {t('settings.people.editor.signIn.optionPersonal', {
              defaultValue: 'Only their own music',
            })}
          </option>
        </select>
      </div>
    </div>
  );
}
