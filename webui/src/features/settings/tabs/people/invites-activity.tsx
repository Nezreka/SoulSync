/**
 * Invites and Activity, moved here from the Profiles modal (PLAN 8.1):
 * the same routes (/api/profiles/invites, /api/profiles/audit) and the same
 * invite maker (init.js openInviteCreator). Activity is the admin log, with
 * the permission changes P0 writes to it said in words.
 */

import { useCallback, useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { AuditEntry, Catalogue, Invite, Person } from './types';

import { getAudit, getInvites, revokeInvite } from './api';
import { Icon } from './icons';
import { ago, auditSentence, isAccessEntry, presetLine, until } from './model';
import { onProfileLayersClosed, openInviteMaker } from './open-editor';
import css from './people.module.css';

const STATE_WORD: Record<Invite['state'], string> = {
  get open() {
    return i18nT('settings.people.invites.stateOpen', { defaultValue: 'Open' });
  },
  get used() {
    return i18nT('settings.people.invites.stateUsed', { defaultValue: 'Used' });
  },
  get revoked() {
    return i18nT('settings.people.invites.stateRevoked', { defaultValue: 'Revoked' });
  },
  get expired() {
    return i18nT('settings.people.invites.stateExpired', { defaultValue: 'Run out' });
  },
};

export function InvitesScreen({
  people,
  onCount,
}: {
  people: Person[];
  onCount?: (open: number) => void;
}) {
  const { t } = useTranslation();
  const [invites, setInvites] = useState<Invite[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useCallback(async () => {
    const r = await getInvites();
    if (!r.ok) {
      setError(r.message);
      return;
    }
    setError(null);
    setInvites(r.data.invites || []);
    onCount?.((r.data.invites || []).filter((i) => i.state === 'open').length);
  }, [onCount]);
  useEffect(() => {
    void load();
    // the invite maker is the old modal: list again once it closes
    return onProfileLayersClosed(() => void load());
  }, [load]);

  const revoke = async (inv: Invite) => {
    const ok = await (window.showConfirmDialog?.({
      title: t('settings.people.invites.revokeTitle', { defaultValue: 'Revoke this invite?' }),
      message: t('settings.people.invites.revokeMessage', {
        defaultValue:
          'The link stops working. Anyone who already joined with it keeps their profile.',
      }),
      confirmText: t('settings.people.invites.revoke', { defaultValue: 'Revoke' }),
      destructive: true,
    }) ?? Promise.resolve(true));
    if (!ok) return;
    const r = await revokeInvite(inv.id);
    window.showToast?.(
      r.ok
        ? t('settings.people.invites.inviteRevoked', { defaultValue: 'Invite revoked' })
        : r.message,
      r.ok ? 'info' : 'error',
    );
    void load();
  };

  return (
    <>
      <div className={css.bar} style={{ marginTop: 0 }}>
        <p className={css.paneSub} style={{ margin: 0 }}>
          {t('settings.people.invites.sub', {
            defaultValue:
              'Send someone a link and they make their own profile. Each link works once.',
          })}
        </p>
        <span className={css.spacer} />
        <button
          type="button"
          className={`${css.btn} ${css.primary}`}
          onClick={() => {
            if (!openInviteMaker())
              window.showToast?.(
                t('settings.people.invites.notReady', {
                  defaultValue: "Invites aren't ready yet. Reload the page.",
                }),
                'error',
              );
          }}
        >
          <Icon name="plus" />
          {t('settings.people.invites.createButton', { defaultValue: 'Create invite link' })}
        </button>
      </div>
      {error ? (
        <p className={css.error}>{error}</p>
      ) : !invites ? (
        <p className={css.empty}>
          {t('settings.people.invites.loading', { defaultValue: 'Loading invites...' })}
        </p>
      ) : !invites.length ? (
        <div className={css.rows}>
          <p className={css.empty}>
            {t('settings.people.invites.empty', {
              defaultValue:
                'No invite links yet. Make one and send it: they pick their own name and PIN, you pick what they can use.',
            })}
          </p>
        </div>
      ) : (
        <ul
          className={css.rows}
          aria-label={t('settings.people.invites.invitesAria', { defaultValue: 'Invites' })}
        >
          {invites.map((inv) => {
            const state = STATE_WORD[inv.state] ? inv.state : 'expired';
            const who = people.find((p) => p.id === inv.used_by)?.name;
            const when =
              state === 'open'
                ? t('settings.people.invites.runsOut', {
                    when: until(inv.expires_at),
                    defaultValue: 'runs out {{when}}',
                  })
                : state === 'used'
                  ? who
                    ? t('settings.people.invites.usedBy', {
                        name: who,
                        when: ago(inv.used_at),
                        defaultValue: 'used by {{name}} {{when}}',
                      })
                    : t('settings.people.invites.usedWhen', {
                        when: ago(inv.used_at),
                        defaultValue: 'used {{when}}',
                      })
                  : state === 'revoked'
                    ? t('settings.people.invites.revokedWhen', {
                        when: ago(inv.revoked_at),
                        defaultValue: 'revoked {{when}}',
                      })
                    : t('settings.people.invites.madeWhen', {
                        when: ago(inv.created_at),
                        defaultValue: 'made {{when}}',
                      });
            return (
              <li key={inv.id} className={`${css.lrow} ${state === 'open' ? '' : css.quiet}`}>
                <span className={css.logIcon} aria-hidden="true">
                  <Icon name="link" />
                </span>
                <div className={css.lrowMain}>
                  <div className={css.t1}>
                    {inv.note ||
                      t('settings.people.invites.inviteLink', { defaultValue: 'Invite link' })}
                  </div>
                  <div className={css.t2}>
                    {[presetLine(inv.preset), when.trim()].filter(Boolean).join(' · ')}
                  </div>
                </div>
                <span className={`${css.state} ${state === 'open' ? css.stateOpen : ''}`}>
                  {STATE_WORD[state]}
                </span>
                {state === 'open' ? (
                  <button type="button" className={css.link} onClick={() => void revoke(inv)}>
                    {t('settings.people.invites.revoke', { defaultValue: 'Revoke' })}
                  </button>
                ) : null}
              </li>
            );
          })}
        </ul>
      )}
    </>
  );
}

const PAGE = 30;

export function ActivityScreen({ catalogue }: { catalogue: Catalogue }) {
  const { t } = useTranslation();
  const [entries, setEntries] = useState<AuditEntry[]>([]);
  const [done, setDone] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [onlyAccess, setOnlyAccess] = useState(false);

  const more = useCallback(async (offset: number) => {
    setLoading(true);
    const r = await getAudit(PAGE, offset);
    setLoading(false);
    if (!r.ok) {
      setError(r.message);
      return;
    }
    setError(null);
    const got = r.data.entries || [];
    setEntries((list) => (offset === 0 ? got : [...list, ...got]));
    setDone(got.length < PAGE);
  }, []);
  useEffect(() => {
    void more(0);
  }, [more]);

  const shown = onlyAccess ? entries.filter(isAccessEntry) : entries;
  return (
    <>
      <div className={css.bar} style={{ marginTop: 0 }}>
        <p className={css.paneSub} style={{ margin: 0 }}>
          {t('settings.people.invites.activitySub', {
            defaultValue: 'Who changed what, newest first.',
          })}
        </p>
        <span className={css.spacer} />
        <div
          className={css.inline}
          role="group"
          aria-label={t('settings.people.invites.showAria', { defaultValue: 'Show' })}
        >
          <button
            type="button"
            className={css.chip}
            aria-pressed={!onlyAccess}
            onClick={() => setOnlyAccess(false)}
          >
            {t('settings.people.invites.everything', { defaultValue: 'Everything' })}
          </button>
          <button
            type="button"
            className={css.chip}
            aria-pressed={onlyAccess}
            onClick={() => setOnlyAccess(true)}
          >
            {t('settings.people.invites.accessChanges', { defaultValue: 'Access changes' })}
          </button>
        </div>
      </div>
      {error ? <p className={css.error}>{error}</p> : null}
      {!error && !loading && !shown.length ? (
        <div className={css.rows}>
          <p className={css.empty}>
            {onlyAccess
              ? t('settings.people.invites.emptyAccess', {
                  defaultValue:
                    'No access changes yet. Policy, template and personal changes show up here.',
                })
              : t('settings.people.invites.emptyAll', {
                  defaultValue:
                    'Nothing yet. Profile changes, access changes and invites show up here.',
                })}
          </p>
        </div>
      ) : null}
      {shown.length ? (
        <ul
          className={css.rows}
          aria-label={t('settings.people.invites.activityAria', { defaultValue: 'Activity' })}
        >
          {shown.map((e) => (
            <li key={e.id} className={css.lrow}>
              <span
                className={`${css.logIcon} ${isAccessEntry(e) ? css.logAccess : ''}`}
                aria-hidden="true"
              >
                <Icon name={isAccessEntry(e) ? 'admin' : 'clock'} />
              </span>
              <div className={css.lrowMain}>
                <div className={`${css.t1} ${css.wrap}`}>{auditSentence(e, catalogue)}</div>
              </div>
              <span className={css.t2} title={e.created_at ? `${e.created_at} UTC` : undefined}>
                {ago(e.created_at)}
              </span>
            </li>
          ))}
        </ul>
      ) : null}
      {!done && entries.length ? (
        <div className={css.more}>
          <button
            type="button"
            className={`${css.btn} ${css.secondary}`}
            disabled={loading}
            onClick={() => void more(entries.length)}
          >
            {loading
              ? t('settings.people.invites.loadingMore', { defaultValue: 'Loading...' })
              : t('settings.people.invites.loadMore', { defaultValue: 'Load more' })}
          </button>
        </div>
      ) : null}
    </>
  );
}
