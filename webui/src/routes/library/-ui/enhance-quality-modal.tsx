import { useQuery } from '@tanstack/react-query';
import { useEffect, useMemo, useRef, useState } from 'react';

import { DialogFrame } from '@/components/dialog/dialog';
import { t as i18nT, useTranslation } from '@/i18n';

import type { LibraryV2EnhanceTrack } from '../-library-v2.types';

import {
  libraryV2EnhanceQueryOptions,
  libraryV2QualityProfilesQueryOptions,
} from '../-library-v2.api';
import styles from './enhance-quality-modal.module.css';
import { LibraryCover } from './library-cover';
import { WishlistIcon } from './list-icons';

/** Enhance Quality (#1062 review, point 2): pick which files below their
 *  quality profile get upgraded, on the Wishlist or not. The picks go on the
 *  Wishlist and are searched right away; the profile alone decides what counts
 *  as better, so a search can come back empty and the Wishlist keeps looking.
 *
 *  one card per release with its cover, the jump it would make once per
 *  release (per track only where the tracks differ). */

interface Release {
  albumId: number;
  title: string;
  year: number | null;
  type: string | null;
  cover: string;
  remote: string | null;
  tracks: LibraryV2EnhanceTrack[];
  /** current and target when every track shares them */
  jump: { current: string; target: string } | null;
}

type Tier = 'lossy' | 'lossless' | 'hires' | 'unknown';

// what a quality label is, for its colour
export function qualityTier(label: string | null | undefined): Tier {
  if (!label) return 'unknown';
  const text = label.toLowerCase();
  if (/\b(24|32)[- ]?bit\b|hi-?res|dsd/.test(text)) return 'hires';
  if (/flac|alac|wav|aiff|ape|wavpack|\bwv\b|lossless/.test(text)) return 'lossless';
  return 'lossy';
}

function targetOf(track: LibraryV2EnhanceTrack): string {
  return track.target ?? track.profile;
}

function groupReleases(tracks: LibraryV2EnhanceTrack[]): Release[] {
  const byId = new Map<number, Release>();
  for (const track of tracks) {
    let release = byId.get(track.album_id);
    if (!release) {
      release = {
        albumId: track.album_id,
        title: track.album_title,
        year: track.album_year ?? null,
        type: track.album_type ?? null,
        cover: track.album_image_url ?? `/api/library/v2/artwork/album/${track.album_id}`,
        remote: track.album_remote_image_url ?? null,
        tracks: [],
        jump: null,
      };
      byId.set(track.album_id, release);
    }
    release.tracks.push(track);
  }
  for (const release of byId.values()) {
    const unknown = i18nT('library.enhanceQuality.unknown', { defaultValue: 'Unknown' });
    const first = release.tracks[0];
    const current = first.current ?? unknown;
    const target = targetOf(first);
    const same = release.tracks.every(
      (t) => (t.current ?? unknown) === current && targetOf(t) === target,
    );
    release.jump = same ? { current, target } : null;
  }
  return [...byId.values()];
}

// the label most of the tracks carry
function mostCommon(values: string[]): string | null {
  const counts = new Map<string, number>();
  for (const value of values) counts.set(value, (counts.get(value) ?? 0) + 1);
  let best: string | null = null;
  let bestCount = 0;
  for (const [value, count] of counts) {
    if (count > bestCount) {
      best = value;
      bestCount = count;
    }
  }
  return best;
}

function releaseMeta(release: Release): string {
  const raw = (release.type ?? '').toLowerCase();
  const type = raw === 'ep' ? 'EP' : raw ? raw.charAt(0).toUpperCase() + raw.slice(1) : null;
  const count = i18nT('library.enhanceQuality.trackCount', {
    count: release.tracks.length,
    defaultValue_one: '{{count}} track',
    defaultValue_other: '{{count}} tracks',
  });
  return [release.year, type, count].filter(Boolean).join(' · ');
}

function QualityJump({ current, target }: { current: string; target: string }) {
  const { t } = useTranslation();
  return (
    <span className={styles.jump}>
      <span
        className={styles.chip}
        data-tier={qualityTier(current)}
        title={t('library.enhanceQuality.fileYouHave', { defaultValue: 'The file you have' })}
      >
        {current}
      </span>
      <svg className={styles.arrow} viewBox="0 0 16 16" aria-hidden="true">
        <path
          d="M2 8h11M9 4l4 4-4 4"
          fill="none"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
      <span
        className={`${styles.chip} ${styles.chipTarget}`}
        data-tier={qualityTier(target)}
        title={t('library.enhanceQuality.profileAsksFor', {
          defaultValue: 'What the quality profile asks for',
        })}
      >
        {target}
      </span>
    </span>
  );
}

function Check({
  checked,
  mixed = false,
  label,
  onChange,
}: {
  checked: boolean;
  mixed?: boolean;
  label: string;
  onChange: () => void;
}) {
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = mixed;
  }, [mixed]);
  return (
    <input
      ref={ref}
      type="checkbox"
      className={styles.check}
      aria-label={label}
      checked={checked}
      onChange={onChange}
      onClick={(event) => event.stopPropagation()}
    />
  );
}

function CoverFallback({ className }: { className: string }) {
  return (
    <span className={`${className} ${styles.coverEmpty}`} aria-hidden="true">
      ♪
    </span>
  );
}

/** Where the modal can ask for another profile's list ("upgrade to"). */
export interface EnhanceScope {
  entity: 'artists' | 'albums';
  id: number;
  /** an album's button reads the artist's list: keep only this album */
  albumId?: number;
}

export function EnhanceQualityModal({
  title,
  tracks: ownTracks,
  onEnhance,
  onClose,
  scope,
  canChooseTarget = false,
}: {
  title: string;
  tracks: LibraryV2EnhanceTrack[];
  onEnhance: (trackIds: number[], targetProfileId: number | null) => void;
  onClose: () => void;
  scope?: EnhanceScope;
  /** the admin may aim one run at another profile (3.6.1's tier picker) */
  canChooseTarget?: boolean;
}) {
  const { t } = useTranslation();
  const choosing = Boolean(scope) && canChooseTarget;
  const [target, setTarget] = useState<number | null>(null);
  const profiles = useQuery({ ...libraryV2QualityProfilesQueryOptions(), enabled: choosing });
  const upgrading = (profiles.data ?? []).filter((p) => p.upgrade_policy !== 'none');
  const targeted = useQuery({
    ...libraryV2EnhanceQueryOptions(scope?.entity ?? 'artists', scope?.id ?? 0, target),
    enabled: choosing && target != null,
  });
  const tracks = useMemo(() => {
    if (target == null) return ownTracks;
    const rows = targeted.data?.tracks ?? [];
    return scope?.albumId != null ? rows.filter((t) => t.album_id === scope.albumId) : rows;
  }, [target, ownTracks, targeted.data, scope?.albumId]);
  const loadingTarget = target != null && targeted.isPending;
  // G15-6: a failed fetch is not "nothing to upgrade"
  // review 4 R4-E-3: a failed background refetch keeps the data on screen;
  // only a fetch that never got any is "couldn't check"
  const targetFailed = target != null && targeted.isError && !targeted.data;
  // each target keeps its own picks, all of its tracks until you change them
  const [picks, setPicks] = useState<Record<string, Set<number>>>({});
  const pickKey = String(target ?? 'own');
  const selected = picks[pickKey] ?? new Set(tracks.map((t) => t.track_id));
  const setSelected = (next: Set<number>) => setPicks((prev) => ({ ...prev, [pickKey]: next }));
  const releases = useMemo(() => groupReleases(tracks), [tracks]);
  const goal = useMemo(() => mostCommon(tracks.map(targetOf)), [tracks]);
  const from = useMemo(
    () =>
      mostCommon(
        tracks.map(
          (item) =>
            item.current ?? i18nT('library.enhanceQuality.unknown', { defaultValue: 'Unknown' }),
        ),
      ),
    [tracks],
  );
  const allPicked = tracks.length > 0 && selected.size === tracks.length;

  function toggle(ids: number[], on: boolean) {
    const next = new Set(selected);
    for (const id of ids) {
      if (on) next.add(id);
      else next.delete(id);
    }
    setSelected(next);
  }

  const stack = releases.slice(0, 3);

  return (
    <DialogFrame
      open
      aria-label={t('library.enhanceQuality.modalAria', {
        defaultValue: 'Enhance Quality — {{title}}',
        title,
      })}
      onOpenChange={(open) => {
        if (!open) onClose();
      }}
      viewportClassName={styles.viewport}
      className={styles.sheet}
    >
      <header className={styles.hero}>
        <div className={styles.wash} aria-hidden="true">
          {stack.map((release) => (
            <LibraryCover
              key={release.albumId}
              src={release.cover}
              remote={release.remote}
              className={styles.washArt}
              fallback={null}
            />
          ))}
        </div>
        <div className={styles.stack} data-count={stack.length} aria-hidden="true">
          {stack.map((release) => (
            <LibraryCover
              key={release.albumId}
              src={release.cover}
              remote={release.remote}
              className={styles.stackArt}
              fallback={<CoverFallback className={styles.stackArt} />}
            />
          ))}
        </div>
        <div className={styles.heroText}>
          <span className={styles.eyebrow}>
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path
                d="M8 1.5l1.6 4.4 4.4 1.6-4.4 1.6L8 13.5 6.4 9.1 2 7.5l4.4-1.6z"
                fill="currentColor"
              />
            </svg>
            {t('library.enhanceQuality.enhanceQuality', { defaultValue: 'Enhance Quality' })}
          </span>
          <h2 className={styles.title}>{title}</h2>
          <p className={styles.summary}>
            {loadingTarget
              ? t('library.enhanceQuality.checkingProfile', {
                  defaultValue: 'Checking what that profile would upgrade…',
                })
              : targetFailed
                ? t('library.enhanceQuality.checkProfileFailed', {
                    defaultValue: 'Couldn’t check that profile.',
                  })
                : tracks.length
                  ? t('library.enhanceQuality.canSoundBetter', {
                      defaultValue: '{{tracks}} on {{releases}} can sound better.',
                      tracks: t('library.enhanceQuality.trackCount', {
                        count: tracks.length,
                        defaultValue_one: '{{count}} track',
                        defaultValue_other: '{{count}} tracks',
                      }),
                      releases: t('library.enhanceQuality.releaseCount', {
                        count: releases.length,
                        defaultValue_one: '{{count}} release',
                        defaultValue_other: '{{count}} releases',
                      }),
                    })
                  : target != null
                    ? t('library.enhanceQuality.meetsThatProfile', {
                        defaultValue: 'Everything here already meets that profile.',
                      })
                    : t('library.enhanceQuality.meetsQualityProfile', {
                        defaultValue: 'Everything here already meets its quality profile.',
                      })}
            {targetFailed ? (
              <button
                type="button"
                className={styles.ghost}
                onClick={() => void targeted.refetch()}
              >
                {t('library.enhanceQuality.tryAgain', { defaultValue: 'Try again' })}
              </button>
            ) : null}
          </p>
          {from && goal ? <QualityJump current={from} target={goal} /> : null}
        </div>
        <button
          type="button"
          className={styles.close}
          aria-label={t('common.action.close', { defaultValue: 'Close' })}
          onClick={onClose}
        >
          <svg viewBox="0 0 16 16" aria-hidden="true">
            <path
              d="M4 4l8 8M12 4l-8 8"
              stroke="currentColor"
              strokeWidth="1.7"
              strokeLinecap="round"
            />
          </svg>
        </button>
      </header>

      <div className={styles.toolbar}>
        <label className={styles.selectAll}>
          <Check
            checked={allPicked}
            mixed={selected.size > 0 && !allPicked}
            label={
              allPicked
                ? t('library.enhanceQuality.deselectAll', { defaultValue: 'Deselect all' })
                : t('library.enhanceQuality.selectAll', { defaultValue: 'Select all' })
            }
            onChange={() =>
              setSelected(allPicked ? new Set() : new Set(tracks.map((t) => t.track_id)))
            }
          />
          <span>
            {allPicked
              ? t('library.enhanceQuality.deselectAll', { defaultValue: 'Deselect all' })
              : t('library.enhanceQuality.selectAll', { defaultValue: 'Select all' })}
          </span>
        </label>
        {choosing && upgrading.length ? (
          <label className={styles.target}>
            <span>{t('library.enhanceQuality.upgradeTo', { defaultValue: 'Upgrade to' })}</span>
            <select
              aria-label={t('library.enhanceQuality.upgradeTo', { defaultValue: 'Upgrade to' })}
              value={target ?? ''}
              onChange={(e) => setTarget(e.target.value ? Number(e.target.value) : null)}
            >
              <option value="">
                {t('library.enhanceQuality.eachTrackProfile', {
                  defaultValue: "Each track's own profile",
                })}
              </option>
              {upgrading.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        <span className={styles.picked}>
          {t('library.enhanceQuality.pickedCount', {
            defaultValue: '{{selected}} of {{total}} picked',
            selected: selected.size,
            total: tracks.length,
          })}
        </span>
      </div>

      <div className={styles.body}>
        {releases.map((release) => {
          const ids = release.tracks.map((t) => t.track_id);
          const picked = ids.filter((id) => selected.has(id)).length;
          return (
            <section key={release.albumId} className={styles.release} data-picked={picked > 0}>
              <div className={styles.releaseHead}>
                <Check
                  checked={picked === ids.length}
                  mixed={picked > 0 && picked < ids.length}
                  label={t('library.enhanceQuality.enhanceAllOf', {
                    defaultValue: 'Enhance all of {{title}}',
                    title: release.title,
                  })}
                  onChange={() => toggle(ids, picked !== ids.length)}
                />
                <LibraryCover
                  src={release.cover}
                  remote={release.remote}
                  className={styles.cover}
                  fallback={<CoverFallback className={styles.cover} />}
                />
                <div className={styles.releaseInfo}>
                  <span className={styles.releaseTitle}>{release.title}</span>
                  <span className={styles.releaseMeta}>{releaseMeta(release)}</span>
                </div>
                {release.jump ? <QualityJump {...release.jump} /> : null}
              </div>
              <ol className={styles.tracks}>
                {release.tracks.map((track) => {
                  const on = selected.has(track.track_id);
                  return (
                    <li key={track.track_id}>
                      <label className={styles.track} data-on={on}>
                        <Check
                          checked={on}
                          label={t('library.enhanceQuality.enhanceTrack', {
                            defaultValue: 'Enhance {{title}}',
                            title: track.title,
                          })}
                          onChange={() => toggle([track.track_id], !on)}
                        />
                        <span className={styles.num}>{track.track_number ?? '·'}</span>
                        <span className={styles.trackTitle}>{track.title}</span>
                        {track.monitored ? (
                          <span
                            className={styles.listed}
                            title={t('library.enhanceQuality.onWishlist', {
                              defaultValue: 'On Wishlist',
                            })}
                          >
                            <WishlistIcon on size={14} />
                            <span className={styles.srOnly}>
                              {t('library.enhanceQuality.onWishlist', {
                                defaultValue: 'On Wishlist',
                              })}
                            </span>
                          </span>
                        ) : null}
                        {release.jump ? null : (
                          <QualityJump
                            current={
                              track.current ??
                              i18nT('library.enhanceQuality.unknown', { defaultValue: 'Unknown' })
                            }
                            target={targetOf(track)}
                          />
                        )}
                      </label>
                    </li>
                  );
                })}
              </ol>
            </section>
          );
        })}
      </div>

      <footer className={styles.footer}>
        <p className={styles.footNote}>
          {selected.size
            ? target != null
              ? t('library.enhanceQuality.pickedMoved', {
                  defaultValue:
                    'Picked tracks move to this profile, go on your Wishlist and are searched now. If no better copy turns up, the Wishlist keeps looking.',
                })
              : t('library.enhanceQuality.pickedSearched', {
                  defaultValue:
                    'Picked tracks go on your Wishlist and are searched now. If no better copy turns up, the Wishlist keeps looking.',
                })
            : t('library.enhanceQuality.pickTracks', {
                defaultValue: 'Pick the tracks to upgrade.',
              })}
        </p>
        <div className={styles.footActions}>
          <button type="button" className={styles.ghost} onClick={onClose}>
            {t('common.action.cancel', { defaultValue: 'Cancel' })}
          </button>
          <button
            type="button"
            className={styles.primary}
            disabled={selected.size === 0 || loadingTarget || targetFailed}
            onClick={() => onEnhance([...selected], target)}
          >
            <svg viewBox="0 0 16 16" aria-hidden="true">
              <path
                d="M8 1.5l1.6 4.4 4.4 1.6-4.4 1.6L8 13.5 6.4 9.1 2 7.5l4.4-1.6z"
                fill="currentColor"
              />
            </svg>
            {t('library.enhanceQuality.enhanceButton', {
              defaultValue: 'Enhance ({{n}})',
              n: selected.size,
            })}
          </button>
        </div>
      </footer>
    </DialogFrame>
  );
}
