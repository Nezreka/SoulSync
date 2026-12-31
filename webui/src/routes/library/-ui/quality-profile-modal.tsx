import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';

import { useModalA11y } from '@/components/dialog/use-modal-a11y';
import { t as i18nT, useTranslation } from '@/i18n';

import type { LibraryV2QualityProfile, LibraryV2QualityProfileSource } from '../-library-v2.types';

import {
  LIBRARY_V2_QUERY_KEY,
  libraryV2QualityProfilesQueryOptions,
  setLibraryV2QualityProfile,
} from '../-library-v2.api';
import styles from './library-v2-page.module.css';

function policyLabel(p: LibraryV2QualityProfile): string {
  if (p.upgrade_policy === 'none')
    return i18nT('library.qualityProfile.upgradesDisabled', { defaultValue: 'Upgrades disabled' });
  if (p.upgrade_policy === 'until_top')
    return i18nT('library.qualityProfile.upgradesUntilTop', {
      defaultValue: 'Upgrades until top quality',
    });
  if (p.upgrade_policy === 'until_cutoff') {
    if (p.upgrade_cutoff_index <= 0)
      return i18nT('library.qualityProfile.upgradesUntilTop', {
        defaultValue: 'Upgrades until top quality',
      });
    // name the target the cutoff points at, not its position in the ladder
    const cutoff = p.ranked_targets?.[p.upgrade_cutoff_index];
    return cutoff?.label
      ? i18nT('library.qualityProfile.upgradesUntilCutoff', {
          defaultValue: 'Upgrades until cutoff: {{label}}',
          label: cutoff.label,
        })
      : i18nT('library.qualityProfile.upgradesUntilCutoffTarget', {
          defaultValue: 'Upgrades until cutoff (target #{{n}})',
          n: p.upgrade_cutoff_index + 1,
        });
  }
  return i18nT('library.qualityProfile.noUpgrades', {
    defaultValue: 'No upgrades once acceptable',
  });
}

/** The profile's ranked targets in one line, best first: what tells two
 *  profiles apart when there are many of them. */
function targetSummary(p: LibraryV2QualityProfile): string {
  const labels = (p.ranked_targets ?? [])
    .map((t) => t.label || t.format?.toUpperCase() || '')
    .filter(Boolean);
  if (labels.length <= 1) return labels[0] ?? '';
  return i18nT('library.qualityProfile.targetsSummary', {
    count: labels.length,
    first: labels[0],
    last: labels[labels.length - 1],
    defaultValue_one: '{{first}} … {{last}} · {{count}} target',
    defaultValue_other: '{{first}} … {{last}} · {{count}} targets',
  });
}

/** Pick + assign a quality profile for an artist/album/track. Pure content —
 *  no modal chrome — so it can be embedded standalone (QualityProfileModal
 *  below) or as a tab inside a bigger modal (the per-track detail modal). */
export function QualityProfilePicker({
  entity,
  id,
  currentProfileId,
  currentProfileSource = 'global',
  currentProfileExplicit = false,
  onSaved,
  readOnly = false,
}: {
  entity: 'artists' | 'albums' | 'tracks';
  id: number;
  currentProfileId: number;
  currentProfileSource?: LibraryV2QualityProfileSource;
  currentProfileExplicit?: boolean;
  onSaved?: () => void;
  /** #2210: a member sees the profile in use, with nothing to pick */
  readOnly?: boolean;
}) {
  const { t } = useTranslation();
  const profilesQuery = useQuery(libraryV2QualityProfilesQueryOptions());
  const queryClient = useQueryClient();
  const mutation = useMutation({
    mutationFn: (profileId: number | null) =>
      // A track has no children to cascade to.
      // §52.3: profile choice is orthogonal to wanted/monitoring intent.
      setLibraryV2QualityProfile(entity, id, profileId, entity !== 'tracks', false),
    onSettled: () => queryClient.invalidateQueries({ queryKey: LIBRARY_V2_QUERY_KEY }),
    onSuccess: () => onSaved?.(),
  });
  const profiles = profilesQuery.data ?? [];
  const currentProfile = profiles.find((profile) => profile.id === currentProfileId);
  const sourceLabel =
    currentProfileSource === 'track'
      ? t('library.qualityProfile.trackOverride', { defaultValue: 'Track override' })
      : currentProfileSource === 'album'
        ? entity === 'albums'
          ? t('library.qualityProfile.albumOverride', { defaultValue: 'Album override' })
          : t('library.qualityProfile.inheritedAlbum', { defaultValue: 'Inherited from album' })
        : currentProfileSource === 'artist'
          ? entity === 'artists'
            ? t('library.qualityProfile.artistOverride', { defaultValue: 'Artist override' })
            : t('library.qualityProfile.inheritedArtist', { defaultValue: 'Inherited from artist' })
          : t('library.qualityProfile.appDefault', { defaultValue: 'App default' });

  if (readOnly) {
    return (
      <>
        <div className={styles.qpHeadRow}>
          <span className={styles.qpManagedHint}>
            {t('library.qualityProfile.effective', {
              defaultValue: 'Effective: {{profile}}',
              profile:
                currentProfile?.name ??
                t('library.qualityProfile.profileN', {
                  defaultValue: 'Profile {{id}}',
                  id: currentProfileId,
                }),
            })}
            {sourceLabel !== t('library.qualityProfile.appDefault', { defaultValue: 'App default' })
              ? ` (${sourceLabel})`
              : ''}
          </span>
        </div>
        {currentProfile ? (
          <div className={styles.qpList}>
            <div className={`${styles.qpOption} ${styles.qpOptionActive} ${styles.qpOptionStatic}`}>
              <span className={styles.qpName}>{currentProfile.name}</span>
              {currentProfile.description ? (
                <span className={styles.qpDesc}>{currentProfile.description}</span>
              ) : null}
              {targetSummary(currentProfile) ? (
                <span className={styles.qpTargets}>{targetSummary(currentProfile)}</span>
              ) : null}
              <span className={styles.qpPolicy}>{policyLabel(currentProfile)}</span>
            </div>
          </div>
        ) : null}
        <p className={styles.muted}>
          {t('library.qualityProfile.adminOnly', {
            defaultValue: 'Quality profiles are up to the admin.',
          })}
        </p>
      </>
    );
  }

  return (
    <>
      <div className={styles.qpHeadRow}>
        <span className={styles.qpManagedHint}>
          {t('library.qualityProfile.effective', {
            defaultValue: 'Effective: {{profile}}',
            profile:
              currentProfile?.name ??
              t('library.qualityProfile.profileN', {
                defaultValue: 'Profile {{id}}',
                id: currentProfileId,
              }),
          })}
          {sourceLabel !== t('library.qualityProfile.appDefault', { defaultValue: 'App default' })
            ? ` (${sourceLabel})`
            : ''}
        </span>
        <button
          type="button"
          className={styles.btnGhost}
          disabled={!currentProfileExplicit || mutation.isPending}
          onClick={() => mutation.mutate(null)}
        >
          {t('library.qualityProfile.useInherited', { defaultValue: 'Use inherited profile' })}
        </button>
      </div>
      <div className={styles.qpList}>
        {profilesQuery.isLoading ? (
          <div className={styles.inlineLoading}>
            {t('library.qualityProfile.loadingProfiles', { defaultValue: 'Loading profiles…' })}
          </div>
        ) : (
          profiles.map((p) => {
            const active = p.id === currentProfileId;
            return (
              <button
                key={p.id}
                type="button"
                className={`${styles.qpOption} ${active ? styles.qpOptionActive : ''}`}
                disabled={mutation.isPending}
                onClick={() => mutation.mutate(p.id)}
              >
                <span className={styles.qpName}>
                  {p.name}
                  {active ? (
                    <span className={styles.qpCurrent}>
                      {t('library.qualityProfile.current', { defaultValue: 'current' })}
                    </span>
                  ) : null}
                  {p.is_default ? (
                    <span className={styles.qpPolicy}>
                      {t('library.qualityProfile.appDefaultLower', { defaultValue: 'app default' })}
                    </span>
                  ) : null}
                </span>
                {p.description ? <span className={styles.qpDesc}>{p.description}</span> : null}
                {targetSummary(p) ? (
                  <span
                    className={styles.qpTargets}
                    title={(p.ranked_targets ?? []).map((t) => t.label).join('\n')}
                  >
                    {targetSummary(p)}
                  </span>
                ) : null}
                <span className={styles.qpPolicy}>{policyLabel(p)}</span>
              </button>
            );
          })
        )}
      </div>
      {mutation.isError ? (
        <div className={styles.mutationError} role="alert">
          <span>
            {mutation.error instanceof Error && mutation.error.message.trim()
              ? mutation.error.message
              : t('library.qualityProfile.saveFailed', {
                  defaultValue: 'Quality profile could not be saved',
                })}
          </span>
          <button
            type="button"
            className={styles.inlineRetry}
            onClick={() => mutation.mutate(mutation.variables ?? null)}
          >
            {t('common.action.retry', { defaultValue: 'Retry' })}
          </button>
        </div>
      ) : null}
    </>
  );
}

/** Pick the quality profile for an artist or album (standalone modal). These
 *  are the app-wide profiles (Settings → Quality) — the exact rows the
 *  wishlist/download pipeline enforces, so assigning one here changes what
 *  gets searched, accepted and upgraded for this artist/album. Per-track
 *  assignment is embedded as a tab in the track detail modal instead. */
export function QualityProfileModal({
  entity,
  id,
  currentProfileId,
  currentProfileSource,
  currentProfileExplicit,
  title,
  onClose,
}: {
  entity: 'artists' | 'albums';
  id: number;
  currentProfileId: number;
  currentProfileSource?: LibraryV2QualityProfileSource;
  currentProfileExplicit?: boolean;
  title: string;
  onClose: () => void;
}) {
  const { t } = useTranslation();
  const a11yRef = useModalA11y<HTMLDivElement>(onClose);
  return (
    <div className={styles.modalBackdrop} role="presentation" onClick={onClose}>
      <div
        className={styles.modal}
        ref={a11yRef}
        tabIndex={-1}
        role="dialog"
        aria-modal="true"
        onClick={(e) => e.stopPropagation()}
      >
        <div className={styles.modalHeader}>
          <h3>{t('library.qualityProfile.title', { defaultValue: 'Quality Profile' })}</h3>
          <button
            type="button"
            className={styles.iconAction}
            title={t('common.action.close', { defaultValue: 'Close' })}
            onClick={onClose}
          >
            ✕
          </button>
        </div>
        <div className={styles.qpHeadRow}>
          <p className={styles.qpSubtitle}>
            {entity === 'artists'
              ? t('library.qualityProfile.entityArtist', { defaultValue: 'Artist' })
              : t('library.qualityProfile.entityAlbum', { defaultValue: 'Album' })}
            : {title}
            {entity === 'artists'
              ? t('library.qualityProfile.artistAppliesAll', {
                  defaultValue: ' — applies to all its albums',
                })
              : ''}
          </p>
          <span className={styles.qpManagedHint}>
            {t('library.qualityProfile.profilesManaged', {
              defaultValue: 'Profiles are managed in Settings → Quality',
            })}
          </span>
        </div>
        <QualityProfilePicker
          entity={entity}
          id={id}
          currentProfileId={currentProfileId}
          currentProfileSource={currentProfileSource}
          currentProfileExplicit={currentProfileExplicit}
          onSaved={onClose}
        />
      </div>
    </div>
  );
}
