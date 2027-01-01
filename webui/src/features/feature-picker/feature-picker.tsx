/**
 * "Make SoulSync yours" (#1909). One place for every profile to pick which
 * parts of SoulSync show up. Each switch saves on its own, the sidebar
 * changes behind the dialog as you go, nothing to confirm.
 *
 * The list, the presets and the rules are the server's (core/ui_features.py).
 * This only draws them and skips what the profile isn't allowed to open
 * anyway, so nobody gets a switch for a page they can't reach.
 *
 * An admin can lock a profile's choice (#2157). Locked, there's no way in
 * (#2164): the sidebar and Settings drop Customize and a stray call opens
 * nothing. A lock that lands while it's open turns it read only; the server
 * refuses the save anyway.
 */

import { Dialog } from '@base-ui/react/dialog';
import { Fragment, useCallback, useEffect, useRef, useState } from 'react';

import type { FeatureDef, FeaturesPayload, FeaturesSave } from '@/shell/features';

import { DialogFrame } from '@/components/dialog';
import { Switch } from '@/components/form/form';
import { t as i18nT, useTranslation } from '@/i18n';
import { type SideId, isFeaturesLocked } from '@/platform/features';

import styles from './feature-picker.module.css';
import { FreeUpSpace } from './free-up-space';
import { FeatureIcon } from './icons';

/** the parts an admin turns on or off for the whole server (#3051), and what
 *  each one is. only the ones the server says it can switch are drawn. */
const SERVER_SIDE_IDS: SideId[] = ['music', 'video', 'games', 'audiobooks', 'podcasts'];

function serverSideDesc(id: SideId): string {
  if (id === 'music') {
    return i18nT('customize.picker.sideDesc.music', {
      defaultValue: 'Your music library, playlists and discovery.',
    });
  }
  if (id === 'video') {
    return i18nT('customize.picker.sideDesc.video', {
      defaultValue: 'Movies, shows and YouTube channels.',
    });
  }
  if (id === 'games') {
    return i18nT('customize.picker.sideDesc.games', {
      defaultValue: 'The retro library and server-hosted play.',
    });
  }
  if (id === 'audiobooks') {
    return i18nT('customize.picker.sideDesc.audiobooks', {
      defaultValue: 'Books, authors you follow and your shelf.',
    });
  }
  return i18nT('customize.picker.sideDesc.podcasts', {
    defaultValue: 'Shows you subscribe to and their episodes.',
  });
}

function sideLabel(id: SideId): string {
  if (id === 'music') {
    return i18nT('customize.picker.sides.music', { defaultValue: 'Music' });
  }
  if (id === 'video') {
    return i18nT('customize.picker.sides.video', { defaultValue: 'Movies & TV' });
  }
  if (id === 'games') {
    return i18nT('customize.picker.sides.games', { defaultValue: 'Games' });
  }
  if (id === 'audiobooks') {
    return i18nT('customize.picker.sides.audiobooks', { defaultValue: 'Audiobooks' });
  }
  return i18nT('customize.picker.sides.podcasts', { defaultValue: 'Podcasts' });
}

/** the pages no choice can hide, shown so nobody worries they'll lose them */
const ALWAYS_IDS = ['search', 'library', 'watchlist', 'wishlist', 'downloads', 'settings'] as const;

function alwaysLabel(id: (typeof ALWAYS_IDS)[number]): string {
  if (id === 'search') {
    return i18nT('customize.picker.always.search', { defaultValue: 'Search' });
  }
  if (id === 'library') {
    return i18nT('customize.picker.always.library', { defaultValue: 'Library' });
  }
  if (id === 'watchlist') {
    return i18nT('customize.picker.always.watchlist', { defaultValue: 'Watchlist' });
  }
  if (id === 'wishlist') {
    return i18nT('customize.picker.always.wishlist', { defaultValue: 'Wishlist' });
  }
  if (id === 'downloads') {
    return i18nT('customize.picker.always.downloads', { defaultValue: 'Downloads' });
  }
  return i18nT('customize.picker.always.settings', { defaultValue: 'Settings' });
}

type ShellGlobals = {
  isPageAllowed?: (page: string) => boolean;
  profileAllowedSides?: () => string;
  _currentProfileName?: string;
};

/** a feature this profile could open. no pages = lives inside other pages.
 *  only a fallback: the server sends `offered` and that wins. */
export function reachable(feature: FeatureDef, g: ShellGlobals = window as ShellGlobals): boolean {
  const sides = typeof g.profileAllowedSides === 'function' ? g.profileAllowedSides() : 'both';
  // a video-only profile can't hide its only side (#2157)
  if (feature.id === 'video' && sides === 'video') return false;
  if (feature.id === 'video' || feature.group === 'video') {
    if (sides === 'music') return false;
  }
  if (!feature.pages.length || typeof g.isPageAllowed !== 'function') return true;
  return feature.pages.some((page) => g.isPageAllowed?.(page));
}

export function FeaturePicker() {
  const { t } = useTranslation();
  const [open, setOpen] = useState(false);
  const [data, setData] = useState<FeaturesPayload | null>(null);
  const [off, setOff] = useState<string[]>([]);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  // saves go out one at a time, so a fast double flip can't land backwards
  const queue = useRef<Promise<unknown>>(Promise.resolve());

  const load = useCallback(async () => {
    setError('');
    const payload = await window.SoulSyncFeatures?.load();
    if (payload) {
      setData(payload);
      setOff(payload.off);
    } else {
      setError(
        i18nT('customize.picker.loadFailed', {
          defaultValue: "Couldn't load your choices. Try again in a moment.",
        }),
      );
    }
  }, []);

  useEffect(() => {
    window.openFeaturePicker = () => {
      if (isFeaturesLocked()) return;
      setOpen(true);
      void load();
    };
    return () => {
      delete window.openFeaturePicker;
    };
  }, [load]);

  const save = useCallback(
    (body: FeaturesSave, optimistic: string[]) => {
      const before = off;
      setOff(optimistic);
      setError('');
      setBusy(true);
      queue.current = queue.current
        .then(async () => {
          const api = window.SoulSyncFeatures;
          if (!api) throw new Error('not ready');
          const payload = await api.save(body);
          setData(payload);
          setOff(payload.off);
        })
        .catch(() => {
          setOff(before);
          setError(
            i18nT('customize.picker.saveFailed', {
              defaultValue: "That didn't save. Check your connection and try again.",
            }),
          );
        })
        .finally(() => setBusy(false));
    },
    [off],
  );

  const locked = !!data?.locked;

  const toggle = (id: string, on: boolean) => {
    if (locked) return;
    const next = on ? off.filter((x) => x !== id) : [...off, id];
    save({ off: next }, next);
  };

  /** the server's switches: one side (#3051), or music and nothing else (#2973) */
  const setServer = async (
    what: { side: SideId; on: boolean } | { music_only: boolean },
  ): Promise<void> => {
    setError('');
    setBusy(true);
    try {
      const res = await fetch('/api/profiles/me/features/background', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
        body: JSON.stringify(what),
      });
      const body = (await res.json().catch(() => null)) as {
        success?: boolean;
        error?: string;
        background?: FeaturesPayload['background'];
        music_only?: FeaturesPayload['music_only'];
      } | null;
      if (!res.ok || !body?.success) {
        setError(
          (res.status === 409 && body?.error) ||
            t('customize.picker.saveFailed', {
              defaultValue: "That didn't save. Check your connection and try again.",
            }),
        );
        return;
      }
      setData((prev) =>
        prev ? { ...prev, background: body.background, music_only: body.music_only } : prev,
      );
      // the menu and the open page follow at once
      void window.SoulSyncFeatures?.load();
    } catch {
      setError(
        t('customize.picker.saveFailed', {
          defaultValue: "That didn't save. Check your connection and try again.",
        }),
      );
    } finally {
      setBusy(false);
    }
  };

  /** off is off for everyone, so it asks when someone else would lose it */
  const setSide = async (side: SideId, on: boolean) => {
    const others = data?.background?.[side]?.others ?? 0;
    const label = sideLabel(side);
    if (!on && others > 0 && window.showConfirmDialog) {
      const ok = await window.showConfirmDialog({
        title: t('customize.picker.confirm.turnOffTitle', {
          defaultValue: 'Turn off {{label}} for everyone?',
          label,
        }),
        message: t('customize.picker.confirm.turnOff', {
          count: others,
          label,
          defaultValue_one:
            "{{count}} other profile still uses it. They won't see it any more and nothing of it runs. Nothing is deleted, and turning it back on brings everything back.",
          defaultValue_other:
            "{{count}} other profiles still use it. They won't see it any more and nothing of it runs. Nothing is deleted, and turning it back on brings everything back.",
        }),
        confirmText: t('customize.picker.confirm.turnOffConfirm', {
          defaultValue: 'Turn off',
        }),
        cancelText: t('customize.picker.confirm.cancel', { defaultValue: 'Cancel' }),
      });
      if (!ok) return;
    }
    await setServer({ side, on });
  };

  const setMusicOnly = async (on: boolean) => {
    const others = data?.music_only?.others ?? 0;
    if (on && others > 0 && window.showConfirmDialog) {
      const ok = await window.showConfirmDialog({
        title: t('customize.picker.confirm.musicOnlyTitle', {
          defaultValue: 'Music only for everyone?',
        }),
        message: t('customize.picker.confirm.musicOnly', {
          count: others,
          defaultValue_one:
            "{{count}} other profile still uses movies & TV, audiobooks, podcasts or games. They won't see them any more. Nothing is deleted, and turning this off brings everything back.",
          defaultValue_other:
            "{{count}} other profiles still use movies & TV, audiobooks, podcasts or games. They won't see them any more. Nothing is deleted, and turning this off brings everything back.",
        }),
        confirmText: t('customize.picker.confirm.musicOnlyConfirm', {
          defaultValue: 'Music only',
        }),
        cancelText: t('customize.picker.confirm.cancel', { defaultValue: 'Cancel' }),
      });
      if (!ok) return;
    }
    await setServer({ music_only: on });
  };

  const pickPreset = (id: string) => {
    if (locked) return;
    const preset = data?.presets.find((p) => p.id === id);
    if (preset) save({ preset: id }, preset.off);
  };

  const resetToDefault = () => {
    if (!locked) save({ reset: true }, off);
  };

  // the video side's own switches mean nothing while the whole side is off,
  // same for charts and news while discover is
  const offered = data?.offered;
  // off for the whole server, a side has no switch of your own to flip
  const goneForAll = (id: string) => data?.background?.[id]?.off === true;
  const features = (data?.features ?? []).filter(
    (f) =>
      (offered ? offered.includes(f.id) : reachable(f)) &&
      !goneForAll(f.id) &&
      !(f.group === 'video' && (off.includes('video') || goneForAll('video'))) &&
      !(f.group === 'music' && goneForAll('music')) &&
      !(f.parent && off.includes(f.parent)),
  );
  const presetNow =
    data?.presets.find((p) => p.off.length === off.length && p.off.every((x) => off.includes(x)))
      ?.id ?? 'custom';
  const shown = features.filter((f) => !off.includes(f.id)).length;
  const name = (window as ShellGlobals)._currentProfileName;
  const musicOnly = data?.music_only;
  const serverSides = SERVER_SIDE_IDS.filter((id) => data?.background?.[id]);
  // a server that runs nothing has no way back in, so the last one stays on
  const onForAll = serverSides.filter((id) => !goneForAll(id));
  const lastOn = serverSides.length > 1 && onForAll.length === 1 ? onForAll[0] : null;
  // search and library are pages of music, movies and games
  const always = (['music', 'video', 'games'] as const).every(goneForAll)
    ? ALWAYS_IDS.slice(2)
    : ALWAYS_IDS;
  const tally = t('customize.picker.status.tally', {
    defaultValue: '{{shown}} of {{total}} extras on{{forName}}',
    shown,
    total: features.length,
    forName: name
      ? t('customize.picker.status.forProfile', {
          defaultValue: ' for {{name}}',
          name,
        })
      : '',
  });

  return (
    <DialogFrame
      open={open}
      onOpenChange={setOpen}
      aria-label={t('customize.picker.title', { defaultValue: 'Make SoulSync yours' })}
      viewportClassName={styles.viewport}
      className={styles.popup}
    >
      <div className={styles.head}>
        <div>
          <Dialog.Title className={styles.title}>
            {t('customize.picker.title', { defaultValue: 'Make SoulSync yours' })}
          </Dialog.Title>
          <Dialog.Description className={styles.lead}>
            {locked
              ? t('customize.picker.leadLocked', {
                  defaultValue:
                    'An admin set what this profile shows. Ask them if you want something changed.',
                })
              : t('customize.picker.lead', {
                  defaultValue: 'Show only what you use. Hidden parts come back with one switch.',
                })}
          </Dialog.Description>
        </div>
        <Dialog.Close
          className={styles.close}
          aria-label={t('customize.picker.close', { defaultValue: 'Close' })}
        >
          <svg
            viewBox="0 0 24 24"
            fill="none"
            stroke="currentColor"
            strokeWidth="1.8"
            strokeLinecap="round"
          >
            <path d="M6 6l12 12M18 6L6 18" />
          </svg>
        </Dialog.Close>
      </div>

      <div className={styles.body}>
        {/* "Simple" is music and little else: no choice on a server without it */}
        {goneForAll('music') ? null : (
          <div
            className={styles.presets}
            role="radiogroup"
            aria-label={t('customize.picker.startFrom', { defaultValue: 'Start from' })}
          >
            {(data?.presets ?? []).map((p) => (
              <button
                key={p.id}
                type="button"
                role="radio"
                aria-checked={presetNow === p.id}
                aria-disabled={locked || undefined}
                disabled={locked}
                className={styles.preset}
                onClick={() => pickPreset(p.id)}
              >
                <span className={styles.presetTitle}>{p.label}</span>
                <span className={styles.presetDesc}>{p.desc}</span>
              </button>
            ))}
          </div>
        )}

        {musicOnly ? (
          <section
            className={styles.group}
            aria-label={t('customize.picker.server.title', {
              defaultValue: 'For the whole server',
            })}
          >
            <h3 className={styles.groupLabel}>
              {t('customize.picker.server.title', { defaultValue: 'For the whole server' })}
            </h3>
            <p className={styles.groupNote}>
              {t('customize.picker.server.note', {
                defaultValue:
                  'What you turn off here is off for everyone, and nothing of it runs. Nothing is deleted, and turning it back on needs no restart.',
              })}
            </p>
            <div className={styles.rows}>
              {serverSides.map((id) => {
                const on = !goneForAll(id);
                return (
                  <Fragment key={id}>
                    <label className={styles.row} data-on={on || undefined}>
                      <span className={styles.icon} aria-hidden="true">
                        <FeatureIcon id={id} />
                      </span>
                      <span className={styles.text}>
                        <span className={styles.rowTitle} id={`fp-server-${id}`}>
                          {sideLabel(id)}
                        </span>
                        <span className={styles.rowDesc}>
                          {!on
                            ? t('customize.picker.server.offForEveryone', {
                                defaultValue: 'Off for everyone. Nothing of it runs.',
                              })
                            : lastOn === id && !musicOnly.fixed
                              ? t('customize.picker.server.onlyOneOn', {
                                  defaultValue: 'The only one on. Turn another one on first.',
                                })
                              : serverSideDesc(id)}
                        </span>
                      </span>
                      <Switch
                        aria-labelledby={`fp-server-${id}`}
                        checked={on}
                        disabled={musicOnly.fixed || busy || lastOn === id}
                        onCheckedChange={(next) => void setSide(id, next)}
                      />
                    </label>
                    {/* the others keep using music's database, so it frees nothing */}
                    {on || id === 'music' ? null : <FreeUpSpace side={id} label={sideLabel(id)} />}
                  </Fragment>
                );
              })}
              <label className={styles.row} data-on={musicOnly.on || undefined}>
                <span className={styles.icon} aria-hidden="true">
                  <FeatureIcon id="music_only" />
                </span>
                <span className={styles.text}>
                  <span className={styles.rowTitle} id="fp-music-only">
                    {t('customize.picker.server.musicOnly', { defaultValue: 'Music only' })}
                  </span>
                  <span className={styles.rowDesc}>
                    {musicOnly.fixed
                      ? t('customize.picker.server.musicOnlyFixed', {
                          defaultValue:
                            'Set by SOULSYNC_MUSIC_ONLY on the server. Take it out and restart to change it here.',
                        })
                      : t('customize.picker.server.musicOnlyNote', {
                          defaultValue:
                            'All of the others off with one switch. Off again, they come back as they were.',
                        })}
                  </span>
                </span>
                <Switch
                  aria-labelledby="fp-music-only"
                  checked={musicOnly.on}
                  disabled={musicOnly.fixed || busy}
                  onCheckedChange={(next) => void setMusicOnly(next)}
                />
              </label>
            </div>
          </section>
        ) : null}

        <div className={styles.always}>
          <span className={styles.groupLabel}>
            {t('customize.picker.always.title', { defaultValue: 'Always here' })}
          </span>
          <div className={styles.chips}>
            {always.map((id) => (
              <span key={id} className={styles.chip}>
                {alwaysLabel(id)}
              </span>
            ))}
          </div>
        </div>

        {(data?.groups ?? []).map((group) => {
          const rows = features.filter((f) => f.group === group.id);
          if (!rows.length) return null;
          return (
            <section key={group.id} className={styles.group} aria-label={group.label}>
              <h3 className={styles.groupLabel}>{group.label}</h3>
              <div className={styles.rows}>
                {rows.map((f) => {
                  const on = !off.includes(f.id);
                  const labelId = `fp-${f.id}`;
                  return (
                    <Fragment key={f.id}>
                      <label className={styles.row} data-on={on || undefined}>
                        <span className={styles.icon} aria-hidden="true">
                          <FeatureIcon id={f.id} />
                        </span>
                        <span className={styles.text}>
                          <span className={styles.rowTitle} id={labelId}>
                            {f.label}
                          </span>
                          <span className={styles.rowDesc}>{f.desc}</span>
                        </span>
                        <Switch
                          aria-labelledby={labelId}
                          checked={on}
                          disabled={locked}
                          onCheckedChange={(next) => toggle(f.id, next)}
                        />
                      </label>
                    </Fragment>
                  );
                })}
              </div>
            </section>
          );
        })}
      </div>

      <div className={styles.foot}>
        <span className={styles.status} role="status" aria-live="polite">
          {error ? (
            <span className={styles.error}>{error}</span>
          ) : busy ? (
            t('customize.picker.status.saving', { defaultValue: 'Saving…' })
          ) : data && locked ? (
            t('customize.picker.status.locked', {
              defaultValue: '{{tally}}. Set by an admin.',
              tally,
            })
          ) : data ? (
            t('customize.picker.status.own', {
              defaultValue: '{{tally}}. Each profile picks its own.',
              tally,
            })
          ) : (
            t('customize.picker.status.loading', { defaultValue: 'Loading…' })
          )}
        </span>
        <span className={styles.actions}>
          {/* back to what an admin set for new profiles, everything if nothing */}
          {data && !locked && !data.follows_default ? (
            <button type="button" className={styles.reset} onClick={resetToDefault} disabled={busy}>
              {t('customize.picker.reset', { defaultValue: 'Reset to default' })}
            </button>
          ) : null}
          <Dialog.Close className={styles.done}>
            {t('customize.picker.done', { defaultValue: 'Done' })}
          </Dialog.Close>
        </span>
      </div>
    </DialogFrame>
  );
}
