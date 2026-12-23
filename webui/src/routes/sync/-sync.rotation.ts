/**
 * Rotating playlists (#2039).
 *
 * A rotating playlist's downloads are removed once the song leaves the
 * playlist. The Expired Download Cleaner does the removing, so everything it
 * keeps (played, favourited, still in another playlist) is still kept. This
 * file reads the server's preview and turns it into the words the settings
 * sheet and the confirm show.
 */

import { t as i18nT } from '@/i18n';

export interface RotationPreview {
  rotating?: boolean;
  /** false for request lists and Liked Songs */
  allowed?: boolean;
  cleaner_enabled?: boolean;
  maintenance_enabled?: boolean;
  dry_run?: boolean;
  rotation_grace?: string;
  /** false: a play does not keep a song that left a rotating playlist (#2047) */
  keep_played?: boolean;
  /** false when the playlist's track list is empty or unreadable */
  membership_known?: boolean;
  downloads?: number;
  left?: number;
  removing?: number;
  waiting?: number;
  kept?: number;
  kept_reasons?: Record<string, number>;
}

export async function fetchRotationPreview(
  playlistId: number | string,
): Promise<RotationPreview | null> {
  try {
    const res = await fetch(`/api/mirrored-playlists/${playlistId}/rotation`);
    if (!res.ok) return null;
    const data = (await res.json()) as RotationPreview & { error?: string };
    return data.error ? null : data;
  } catch {
    return null;
  }
}

const REASONS: ReadonlyArray<[string, () => string]> = [
  [
    'other_playlist',
    () => i18nT('sync.rotation.reasonOtherPlaylist', { defaultValue: 'in another playlist' }),
  ],
  ['played', () => i18nT('sync.rotation.reasonPlayed', { defaultValue: 'played' })],
  ['curated', () => i18nT('sync.rotation.reasonCurated', { defaultValue: 'favourited or rated' })],
  ['unknown', () => i18nT('sync.rotation.reasonUnknown', { defaultValue: 'play count unknown' })],
  [
    'older',
    () => i18nT('sync.rotation.reasonOlder', { defaultValue: 'from before a library rebuild' }),
  ],
  [
    'unverified',
    () => i18nT('sync.rotation.reasonUnverified', { defaultValue: 'favourites not checked yet' }),
  ],
];

const WAITS: Readonly<Record<string, () => string>> = {
  none: () => i18nT('sync.rotation.waitNone', { defaultValue: 'on the next cleaner run' }),
  '1d': () => i18nT('sync.rotation.wait1d', { defaultValue: 'a day after they leave' }),
  '3d': () => i18nT('sync.rotation.wait3d', { defaultValue: '3 days after they leave' }),
  '1w': () => i18nT('sync.rotation.wait1w', { defaultValue: 'a week after they leave' }),
};

/** what has left this playlist and what happens to it, in one line */
export function rotationSummary(p: RotationPreview | null): string {
  if (!p) return '';
  if (!p.downloads) {
    return i18nT('sync.rotation.summaryNothingDownloaded', {
      defaultValue: 'Nothing downloaded from this playlist yet',
    });
  }
  if (!p.membership_known) {
    return i18nT('sync.rotation.summaryMembershipUnknown', {
      defaultValue: "Can't tell which songs have left until it has tracks",
    });
  }
  const left = p.left ?? 0;
  if (!left) {
    return i18nT('sync.rotation.summaryNothingLeft', {
      defaultValue: 'No downloaded songs have left this playlist',
    });
  }
  const parts = [
    i18nT('sync.rotation.summaryLeft', {
      count: left,
      defaultValue_one: '{{count}} downloaded song has left',
      defaultValue_other: '{{count}} downloaded songs have left',
    }),
  ];
  const removing = p.removing ?? 0;
  parts.push(
    p.rotating
      ? i18nT('sync.rotation.summaryRemoving', {
          defaultValue: '{{count}} will be removed',
          count: removing,
        })
      : i18nT('sync.rotation.summaryWouldRemove', {
          defaultValue: '{{count}} would be removed',
          count: removing,
        }),
  );
  const kept = p.kept ?? 0;
  if (kept) {
    const why = REASONS.filter(([key]) => (p.kept_reasons?.[key] ?? 0) > 0).map(([, label]) =>
      label(),
    );
    parts.push(
      why.length
        ? i18nT('sync.rotation.summaryKeptWithReasons', {
            defaultValue: '{{count}} kept ({{reasons}})',
            count: kept,
            reasons: why.join(', '),
          })
        : i18nT('sync.rotation.summaryKept', {
            defaultValue: '{{count}} kept',
            count: kept,
          }),
    );
  }
  return parts.join(' · ');
}

/** how and when removals happen, only worth saying once it is rotating */
export function rotationStatus(p: RotationPreview | null): string {
  if (!p || !p.rotating) return '';
  if (p.maintenance_enabled === false) {
    return i18nT('sync.rotation.statusMaintenancePaused', {
      defaultValue: 'Library maintenance is paused, so nothing is removed until it is back on',
    });
  }
  if (p.cleaner_enabled === false) {
    return i18nT('sync.rotation.statusCleanerOff', {
      defaultValue: 'The Expired Download Cleaner is off, so nothing is removed',
    });
  }
  const when = (WAITS[p.rotation_grace ?? '1d'] ?? WAITS['1d'])();
  return p.dry_run === false
    ? i18nT('sync.rotation.statusAutoDelete', {
        defaultValue: 'Files are deleted automatically, {{when}}',
        when,
      })
    : i18nT('sync.rotation.statusDryRun', {
        defaultValue:
          "Dry run is on: removals wait in the cleaner's findings for you to approve, {{when}}",
        when,
      });
}

/** the confirm shown before a playlist is made rotating */
export function rotationConfirmMessage(name: string, p: RotationPreview | null): string {
  const lines = [
    i18nT('sync.rotation.confirmIntro', {
      defaultValue:
        'Songs "{{name}}" downloaded are removed from your library once they leave the playlist.',
      name,
    }),
    p?.keep_played === false
      ? i18nT('sync.rotation.confirmKeepRulesNoPlayed', {
          defaultValue:
            'Anything you favourited, rated or still have in another playlist is kept. Played songs are not.',
        })
      : i18nT('sync.rotation.confirmKeepRules', {
          defaultValue:
            'Anything you played, favourited, rated or still have in another playlist is kept.',
        }),
  ];
  if (p && p.membership_known && (p.left ?? 0) > 0) {
    lines.push(
      i18nT('sync.rotation.confirmAlreadyLeft', {
        count: p.left ?? 0,
        removing: p.removing ?? 0,
        defaultValue_one:
          '{{count}} downloaded song has already left, {{removing}} would be removed.',
        defaultValue_other:
          '{{count}} downloaded songs have already left, {{removing}} would be removed.',
      }),
    );
  }
  if (p && p.cleaner_enabled === false) {
    lines.push(
      i18nT('sync.rotation.confirmCleanerOn', {
        defaultValue: 'This turns on the Expired Download Cleaner.',
      }),
    );
  }
  lines.push(
    p && p.dry_run === false
      ? i18nT('sync.rotation.confirmDryRunOff', {
          defaultValue: 'Dry run is off, so files are deleted automatically.',
        })
      : i18nT('sync.rotation.confirmDryRunOn', {
          defaultValue:
            "Dry run is on, so removals wait in the cleaner's findings for you to approve.",
        }),
  );
  return lines.join(' ');
}
