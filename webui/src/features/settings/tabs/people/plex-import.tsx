/**
 * Import Plex users (#2319): everyone the Plex server is shared with, and
 * whether a SoulSync profile is already them. Picked people get a profile
 * linked to their Plex account, so Sign in with Plex lands on it any time,
 * even with new Plex sign-ups turned off. A profile that may already be them
 * (the same name, or their Plex home user link) can get the link instead.
 */

import { useEffect, useMemo, useState } from 'react';

import { DialogBody, DialogFooter, DialogFrame, DialogHeader } from '@/components/dialog';
import { t as i18nT, useTranslation } from '@/i18n';

import type { Template } from './types';

import {
  type PlexImportList,
  type PlexImportResult,
  type PlexImportUser,
  getPlexImport,
  postPlexImport,
} from './api';
import css from './people.module.css';

type Load =
  | { status: 'loading' }
  | { status: 'error'; message: string }
  | { status: 'ready'; data: PlexImportList };

const STATUS_WORD: Record<PlexImportResult['status'], string> = {
  get created() {
    return i18nT('settings.people.plex.statusCreated', { defaultValue: 'Added' });
  },
  get linked() {
    return i18nT('settings.people.plex.statusLinked', { defaultValue: 'Linked' });
  },
  get exists() {
    return i18nT('settings.people.plex.statusExists', { defaultValue: 'Already here' });
  },
  get skipped() {
    return i18nT('settings.people.plex.statusSkipped', { defaultValue: 'Skipped' });
  },
  get failed() {
    return i18nT('settings.people.plex.statusFailed', { defaultValue: "Didn't work" });
  },
};

function subLine(u: PlexImportUser): string {
  const bits: string[] = [];
  if (u.title && u.username && u.title !== u.username) bits.push(u.title);
  if (u.email) bits.push(u.email);
  if (u.managed)
    bits.push(
      i18nT('settings.people.plex.managedHome', {
        defaultValue: 'Managed home user, signs in with a password instead',
      }),
    );
  else if (u.home) bits.push(i18nT('settings.people.plex.homeUser', { defaultValue: 'Home user' }));
  return bits.join(' · ');
}

function PlexAvatar({ user }: { user: PlexImportUser }) {
  const [broken, setBroken] = useState(false);
  return (
    <span className={css.av} aria-hidden="true">
      {user.thumb && !broken ? (
        <img src={user.thumb} alt="" referrerPolicy="no-referrer" onError={() => setBroken(true)} />
      ) : (
        (user.name || '?').charAt(0).toUpperCase()
      )}
    </span>
  );
}

export function PlexImportDialog({
  open,
  onClose,
  templates,
  signupTemplateId,
  onImported,
}: {
  open: boolean;
  onClose: () => void;
  templates: Template[];
  signupTemplateId: number | null;
  onImported?: () => void;
}) {
  const { t } = useTranslation();
  const [load, setLoad] = useState<Load>({ status: 'loading' });
  const [picked, setPicked] = useState<Set<string>>(() => new Set());
  // per guessed match: true = link that profile, false = a new profile
  const [linkGuess, setLinkGuess] = useState<Record<string, boolean>>({});
  const [templateId, setTemplateId] = useState<number | null>(signupTemplateId);
  const [query, setQuery] = useState('');
  const [busy, setBusy] = useState(false);
  const [results, setResults] = useState<PlexImportResult[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!open) return;
    const ctrl = new AbortController();
    setLoad({ status: 'loading' });
    setPicked(new Set());
    setLinkGuess({});
    setResults(null);
    setError(null);
    setQuery('');
    getPlexImport(ctrl.signal)
      .then((r) => {
        if (ctrl.signal.aborted) return;
        if (!r.ok) {
          setLoad({ status: 'error', message: r.message });
          return;
        }
        setLoad({ status: 'ready', data: r.data });
        setTemplateId((cur) => cur ?? r.data.signup_template_id);
      })
      .catch(() => {
        // closed first
      });
    return () => ctrl.abort();
  }, [open]);

  useEffect(() => {
    if (open) setTemplateId(signupTemplateId);
  }, [open, signupTemplateId]);

  const users = load.status === 'ready' ? load.data.users : [];
  const importable = useMemo(() => users.filter((u) => u.match !== 'linked'), [users]);
  const shown = useMemo(() => {
    const q = query.trim().toLowerCase();
    if (!q) return users;
    return users.filter((u) =>
      [u.name, u.title, u.email].some((s) => (s || '').toLowerCase().includes(q)),
    );
  }, [users, query]);
  const allPicked = importable.length > 0 && importable.every((u) => picked.has(u.id));

  const toggle = (id: string) =>
    setPicked((s) => {
      const next = new Set(s);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  const toggleAll = () => setPicked(allPicked ? new Set() : new Set(importable.map((u) => u.id)));

  const run = async () => {
    const chosen = importable.filter((u) => picked.has(u.id));
    if (!chosen.length) return;
    setBusy(true);
    setError(null);
    const r = await postPlexImport({
      users: chosen.map((u) =>
        u.profile && u.match !== 'linked' && (linkGuess[u.id] ?? true)
          ? { id: u.id, profile_id: u.profile.id }
          : { id: u.id },
      ),
      template_id: templateId,
    });
    setBusy(false);
    if (!r.ok) {
      setError(r.message);
      return;
    }
    setResults(r.data.results);
    const added = r.data.results.filter((x) => x.status === 'created' || x.status === 'linked');
    window.showToast?.(
      added.length
        ? t('settings.people.plex.importedCount', {
            count: added.length,
            defaultValue_one: '{{count}} person imported from Plex',
            defaultValue_other: '{{count}} people imported from Plex',
          })
        : t('settings.people.plex.nobodyNew', { defaultValue: 'Nobody new to import' }),
      added.length ? 'success' : 'info',
    );
    if (added.length) onImported?.();
  };

  const signinOff = load.status === 'ready' && !load.data.signin_enabled;
  const count = importable.filter((u) => picked.has(u.id)).length;

  return (
    <DialogFrame open={open} onOpenChange={(o) => (o ? undefined : onClose())}>
      <DialogHeader
        title={t('settings.people.plex.dialogTitle', { defaultValue: 'Import Plex users' })}
        closeLabel={t('common.action.close', { defaultValue: 'Close' })}
      >
        {t('settings.people.plex.dialogSub', {
          defaultValue:
            'Everyone your Plex server is shared with. Each one gets a profile linked to their Plex account, so Sign in with Plex lands on it.',
        })}
      </DialogHeader>
      <DialogBody>
        {signinOff ? (
          <p className={css.paneSub} role="note">
            {t('settings.people.plex.signinOff', {
              defaultValue:
                'Sign in with Plex is off. Turn it on under System, Security so they can sign in. New Plex sign-ups can stay off: imported people get in either way.',
            })}
          </p>
        ) : null}
        {load.status === 'loading' ? (
          <p className={css.empty}>
            {t('settings.people.plex.asking', { defaultValue: 'Asking Plex who has access...' })}
          </p>
        ) : load.status === 'error' ? (
          <p className={css.error} role="alert">
            {load.message}
          </p>
        ) : results ? (
          <ul
            className={`${css.rows} ${css.scrollRows}`}
            aria-label={t('settings.people.plex.resultsAria', { defaultValue: 'Import results' })}
          >
            {results.map((x) => (
              <li key={x.plex_id} className={css.lrow}>
                <div className={css.lrowMain}>
                  <div className={css.t1}>
                    {x.name ||
                      t('settings.people.plex.userFallback', { defaultValue: 'Plex user' })}
                  </div>
                  <div className={css.t2}>{x.message}</div>
                </div>
                <span
                  className={`${css.state} ${x.status === 'created' || x.status === 'linked' ? css.stateOpen : ''}`}
                >
                  {STATUS_WORD[x.status] ?? x.status}
                </span>
              </li>
            ))}
          </ul>
        ) : !users.length ? (
          <p className={css.empty}>
            {t('settings.people.plex.noUsers', {
              defaultValue: "Your Plex server isn't shared with anyone yet.",
            })}
          </p>
        ) : (
          <>
            <div className={css.bar} style={{ marginTop: 0 }}>
              <label className={css.search}>
                <span className={css.srOnly}>
                  {t('settings.people.plex.findUser', { defaultValue: 'Find a Plex user' })}
                </span>
                <input
                  type="search"
                  placeholder={t('settings.people.plex.findUser', {
                    defaultValue: 'Find a Plex user',
                  })}
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  autoComplete="off"
                />
              </label>
              <span className={css.spacer} />
              <label className={css.t2}>
                <input
                  type="checkbox"
                  checked={allPicked}
                  disabled={!importable.length}
                  onChange={toggleAll}
                />{' '}
                {t('settings.people.plex.pickAll', { defaultValue: 'Pick everyone new' })}
              </label>
            </div>
            <ul
              className={`${css.rows} ${css.scrollRows}`}
              aria-label={t('settings.people.plex.usersAria', { defaultValue: 'Plex users' })}
            >
              {shown.map((u) => {
                const linked = u.match === 'linked';
                const guess = !linked && u.profile;
                return (
                  <li key={u.id} className={`${css.lrow} ${linked ? css.quiet : ''}`}>
                    <input
                      type="checkbox"
                      aria-label={t('settings.people.plex.importUserAria', {
                        name: u.name,
                        defaultValue: 'Import {{name}}',
                      })}
                      checked={linked || picked.has(u.id)}
                      disabled={linked || busy}
                      onChange={() => toggle(u.id)}
                    />
                    <PlexAvatar user={u} />
                    <div className={css.lrowMain}>
                      <div className={css.t1}>{u.name}</div>
                      <div className={css.t2}>{subLine(u)}</div>
                    </div>
                    {linked && u.profile ? (
                      <span className={css.state}>
                        {t('settings.people.plex.inSoulsync', {
                          name: u.profile.name,
                          defaultValue: 'In SoulSync as {{name}}',
                        })}
                      </span>
                    ) : guess && u.profile ? (
                      <select
                        aria-label={t('settings.people.plex.linkAria', {
                          name: u.name,
                          defaultValue: 'What to do with {{name}}',
                        })}
                        value={(linkGuess[u.id] ?? true) ? 'link' : 'new'}
                        disabled={busy}
                        onChange={(e) =>
                          setLinkGuess((g) => ({ ...g, [u.id]: e.target.value === 'link' }))
                        }
                      >
                        <option value="link">
                          {t('settings.people.plex.linkTo', {
                            name: u.profile.name,
                            defaultValue: 'Link to {{name}}',
                          })}
                        </option>
                        <option value="new">
                          {t('settings.people.plex.newProfile', { defaultValue: 'New profile' })}
                        </option>
                      </select>
                    ) : (
                      <span className={`${css.state} ${css.stateOpen}`}>
                        {t('settings.people.plex.newBadge', { defaultValue: 'New' })}
                      </span>
                    )}
                  </li>
                );
              })}
            </ul>
          </>
        )}
        {error ? (
          <p className={css.error} role="alert">
            {error}
          </p>
        ) : null}
      </DialogBody>
      <DialogFooter>
        {results || load.status !== 'ready' ? (
          <button type="button" className={`${css.btn} ${css.secondary}`} onClick={onClose}>
            {results
              ? t('settings.people.plex.done', { defaultValue: 'Done' })
              : t('common.action.close', { defaultValue: 'Close' })}
          </button>
        ) : (
          <>
            <label className={css.t2}>
              {t('settings.people.plex.followLabel', { defaultValue: 'New profiles follow' })}{' '}
              <select
                aria-label={t('settings.people.plex.followLabel', {
                  defaultValue: 'New profiles follow',
                })}
                value={templateId ?? ''}
                disabled={busy}
                onChange={(e) => setTemplateId(e.target.value ? Number(e.target.value) : null)}
              >
                {templates.map((tpl) => (
                  <option key={tpl.id} value={tpl.id}>
                    {tpl.name}
                    {tpl.id === signupTemplateId
                      ? t('settings.people.plex.signupSuffix', {
                          defaultValue: ' (new people start as)',
                        })
                      : ''}
                  </option>
                ))}
              </select>
            </label>
            <span className={css.spacer} />
            <button type="button" className={`${css.btn} ${css.secondary}`} onClick={onClose}>
              {t('common.action.cancel', { defaultValue: 'Cancel' })}
            </button>
            <button
              type="button"
              className={`${css.btn} ${css.primary}`}
              disabled={!count || busy}
              onClick={() => void run()}
            >
              {busy
                ? t('settings.people.plex.importing', { defaultValue: 'Importing...' })
                : count
                  ? t('settings.people.plex.importCount', {
                      count,
                      defaultValue: 'Import {{count}}',
                    })
                  : t('settings.people.plex.importButton', { defaultValue: 'Import' })}
            </button>
          </>
        )}
      </DialogFooter>
    </DialogFrame>
  );
}
