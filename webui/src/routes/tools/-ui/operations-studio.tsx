/**
 * The top of the Jobs panel: what is running, the checks that queue a few
 * jobs together, and the areas the jobs are grouped into. Same on both
 * sides; what differs (the areas, the checks) comes from a per-side table.
 *
 * This used to be "Simple mode", a second page with its own health number,
 * its own triage cards and an album grid. Those now live once, on the
 * Findings pill. What stayed here is the part about RUNNING things.
 *
 * The triage rule is still defined here because the areas and the findings
 * inbox both sort by it:
 *
 *   safe to fix      fixable, touches no file, starts no download
 *   needs your call  fixable, but moves/deletes/renames files or downloads
 *   review only      no automatic fix; something for you to look at
 */

import { useCallback, useEffect, useMemo, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
import { SHELL_LIBRARY_SCOPE_CHANGED_EVENT } from '@/platform/shell/bridge';

import type { FindingGroup, FindingTypeInfo } from '../-tools.groups';
import type { RepairJob, RepairJobProgress } from '../-tools.types';

import {
  fetchFindingGroups,
  runRepairJob,
  setRepairJobEnabled,
  stopRepairJob,
} from '../-tools.api';
import { repairJobBadge } from '../-tools.core';
import { isSafeType } from '../-tools.groups';
import { useToolsMedia, type ToolsMedia } from '../-tools.media';

function toast(message: string, type = 'info') {
  window.showToast?.(message, type);
}

export interface StrategicPillar {
  id: string;
  category: string;
  title: string;
  icon: string;
  glow: string;
  tagline: string;
  description: string;
  jobIds: readonly string[];
  findingTypes: readonly string[];
}

export const STRATEGIC_PILLARS: readonly StrategicPillar[] = [
  {
    id: 'audio',
    category: 'Audio quality',
    get title() {
      return i18nT('tools.opsStudio.musicPillars.audio.title', {
        defaultValue: 'Audio Fidelity & Integrity',
      });
    },
    icon: '🎵',
    glow: '244, 114, 182',
    get tagline() {
      return i18nT('tools.opsStudio.musicPillars.audio.tagline', {
        defaultValue: 'Whether the audio is what it claims to be, and good enough',
      });
    },
    get description() {
      return i18nT('tools.opsStudio.musicPillars.audio.description', {
        defaultValue:
          'Finds files that fail to decode, FLAC made from a lossy source, 30-second preview clips saved as full tracks, AAC that shows 0:00, and files below their quality profile.',
      });
    },
    jobIds: [
      'audio_corruption_detector',
      'fake_lossless_detector',
      'short_preview_track',
      'streamed_aac_repair',
      'quality_profile_audit',
    ],
    findingTypes: [
      'corrupt_audio',
      'fake_lossless',
      'quality_upgrade',
      'quality_upgrade_review',
      'quality_format_not_targeted',
      'quality_unknown',
      'short_preview_track',
      'zero_length_mp4',
    ],
  },
  {
    id: 'metadata',
    category: 'Tags & metadata',
    get title() {
      return i18nT('tools.opsStudio.musicPillars.metadata.title', {
        defaultValue: 'Metadata & Tag Perfection',
      });
    },
    icon: '🏷️',
    glow: '129, 140, 248',
    get tagline() {
      return i18nT('tools.opsStudio.musicPillars.metadata.tagline', {
        defaultValue: 'What is written on and about your tracks',
      });
    },
    get description() {
      return i18nT('tools.opsStudio.musicPillars.metadata.description', {
        defaultValue:
          'Splits combined artists, cleans genres, lines up track numbers and release years, and flags tracks filed under the wrong album.',
      });
    },
    jobIds: [
      'album_tag_consistency',
      'use_file_tags',
      'one_genre',
      'compilation_origins',
      'artist_merge_review',
      'provider_id_check',
      'metadata_integrity',
      'album_release_year_repair',
      'comma_artist_splitter',
      'genre_cleanup',
      'suspect_album_tag_detector',
      'track_number_repair',
      'mbid_mismatch_detector',
      'untagged_downloads',
      // the two jobs behind the biggest tag types. they only report (neither
      // fixes by itself), so checking or scheduling the area can't write a file
      'library_retag',
      'album_edition_review',
      'misfiled_song_repair',
    ],
    findingTypes: [
      'album_tag_inconsistency',
      'file_tags_differ',
      'album_genre_differs',
      'compilation_track_origin',
      'artist_merge_made',
      'artist_merge_doubt',
      'artist_merged_by_mistake',
      'provider_id_mismatch',
      'wrong_recording',
      'changed_release_facts',
      'mass_metadata_change',
      'album_release_year_mismatch',
      'comma_artist_split',
      'genre_cleanup',
      'suspect_album_tag',
      'misfiled_song_repair',
      'track_number_mismatch',
      'untagged_download',
      // the two biggest tag types had no area, so this one read "Clean" over
      // tens of thousands of open findings
      'library_retag',
      'canonical_version',
    ],
  },
  {
    id: 'media',
    category: 'Artwork & lyrics',
    get title() {
      return i18nT('tools.opsStudio.musicPillars.media.title', {
        defaultValue: 'Media & Artwork Enrichment',
      });
    },
    icon: '🎨',
    glow: '251, 191, 36',
    get tagline() {
      return i18nT('tools.opsStudio.musicPillars.media.tagline', {
        defaultValue: 'The extras that make a library feel finished',
      });
    },
    get description() {
      return i18nT('tools.opsStudio.musicPillars.media.description', {
        defaultValue:
          'Fills in synced lyrics, album and artist artwork, and ReplayGain loudness tags.',
      });
    },
    jobIds: ['missing_lyrics', 'missing_cover_art', 'replaygain_filler'],
    findingTypes: ['missing_lyrics', 'missing_cover_art', 'missing_replaygain', 'replaygain_retag'],
  },
  {
    id: 'hygiene',
    category: 'Files & storage',
    get title() {
      return i18nT('tools.opsStudio.musicPillars.hygiene.title', {
        defaultValue: 'Storage & Library Hygiene',
      });
    },
    icon: '📦',
    glow: '56, 189, 248',
    get tagline() {
      return i18nT('tools.opsStudio.musicPillars.hygiene.tagline', {
        defaultValue: 'Find unlinked files, missing paths, and empty folders',
      });
    },
    get description() {
      return i18nT('tools.opsStudio.musicPillars.hygiene.description', {
        defaultValue:
          'Finds duplicate copies of a song, orphan audio files, stale library paths, and empty folders.',
      });
    },
    jobIds: [
      'native_duplicate_detector',
      'orphan_file_detector',
      'dead_file_cleaner',
      'empty_folder_cleaner',
    ],
    findingTypes: [
      'native_duplicate_tracks',
      'native_duplicate_releases',
      'duplicate_tracks',
      'orphan_file',
      'dead_file',
      'library_unreachable',
      'empty_folder',
    ],
  },
] as const;

export interface PlaybookPreset {
  id: string;
  title: string;
  subtitle: string;
  icon: string;
  jobIds: readonly string[];
}

export const PLAYBOOK_PRESETS: readonly PlaybookPreset[] = [
  {
    id: 'tune_up',
    get title() {
      return i18nT('tools.opsStudio.musicPlaybooks.tuneUp.title', {
        defaultValue: 'Full Library Tune-Up',
      });
    },
    get subtitle() {
      return i18nT('tools.opsStudio.musicPlaybooks.tuneUp.subtitle', {
        defaultValue: 'One pass over audio, tags, artwork, lyrics and duplicates',
      });
    },
    icon: '🛡️',
    jobIds: [
      'audio_corruption_detector',
      'album_tag_consistency',
      'missing_lyrics',
      'missing_cover_art',
      // the duplicates the subtitle promises (3.6.1's duplicate_detector)
      'native_duplicate_detector',
      'empty_folder_cleaner',
    ],
  },
  {
    id: 'audio_sweep',
    get title() {
      return i18nT('tools.opsStudio.musicPlaybooks.audioSweep.title', {
        defaultValue: 'Audio Fidelity Sweep',
      });
    },
    get subtitle() {
      return i18nT('tools.opsStudio.musicPlaybooks.audioSweep.subtitle', {
        defaultValue:
          'Broken files, fake FLAC, preview clips and tracks below your quality profile',
      });
    },
    icon: '🎵',
    jobIds: [
      'audio_corruption_detector',
      'fake_lossless_detector',
      'short_preview_track',
      // 3.6.1's quality check (quality_upgrade_scanner) lives on as this
      'quality_profile_audit',
    ],
  },
  {
    id: 'metadata_polish',
    get title() {
      return i18nT('tools.opsStudio.musicPlaybooks.metadataPolish.title', {
        defaultValue: 'Metadata Polish',
      });
    },
    get subtitle() {
      return i18nT('tools.opsStudio.musicPlaybooks.metadataPolish.subtitle', {
        defaultValue: 'Album tags, combined artists, genres and track numbers',
      });
    },
    icon: '🏷️',
    jobIds: [
      'album_tag_consistency',
      'comma_artist_splitter',
      'genre_cleanup',
      'track_number_repair',
    ],
  },
  {
    id: 'enrichment_pass',
    get title() {
      return i18nT('tools.opsStudio.musicPlaybooks.enrichmentPass.title', {
        defaultValue: 'Media Enrichment',
      });
    },
    get subtitle() {
      return i18nT('tools.opsStudio.musicPlaybooks.enrichmentPass.subtitle', {
        defaultValue: 'Lyrics, cover art and loudness tags',
      });
    },
    icon: '🎨',
    jobIds: ['missing_lyrics', 'missing_cover_art', 'replaygain_filler'],
  },
] as const;

export const VIDEO_PILLARS: readonly StrategicPillar[] = [
  {
    id: 'files',
    category: 'Files & storage',
    get title() {
      return i18nT('tools.opsStudio.videoPillars.files.title', {
        defaultValue: 'Files & Storage',
      });
    },
    icon: '📦',
    glow: '56, 189, 248',
    get tagline() {
      return i18nT('tools.opsStudio.videoPillars.files.tagline', {
        defaultValue: 'Broken files, extra copies, names and disk you could reclaim',
      });
    },
    get description() {
      return i18nT('tools.opsStudio.videoPillars.files.description', {
        defaultValue:
          'Finds truncated or stub files, titles you own twice, file names that drift from your templates, watched movies taking up disk, the titles that have earned their space least, and YouTube downloads whose file is gone.',
      });
    },
    jobIds: [
      'broken_files',
      'duplicate_movies',
      'naming_conformance',
      'watched_cleanup',
      'shelf_life',
      'youtube_ghosts',
    ],
    findingTypes: [
      'broken_file',
      'duplicate_movie',
      'duplicate_episode',
      'naming_mismatch',
      'naming_id_missing',
      'watched_cleanup',
      'shelf_life',
      'youtube_ghost',
      'youtube_mass_missing',
    ],
  },
  {
    id: 'quality',
    category: 'Quality',
    get title() {
      return i18nT('tools.opsStudio.videoPillars.quality.title', {
        defaultValue: 'Picture & Subtitles',
      });
    },
    icon: '🎞️',
    glow: '244, 114, 182',
    get tagline() {
      return i18nT('tools.opsStudio.videoPillars.quality.tagline', {
        defaultValue: 'Upgrades to your quality cutoff, and subtitles in your languages',
      });
    },
    get description() {
      return i18nT('tools.opsStudio.videoPillars.quality.description', {
        defaultValue:
          'Finds movies and episodes whose best file sits below the cutoff in your quality profile, and videos with no subtitles in the languages you watch in.',
      });
    },
    jobIds: ['quality_upgrade', 'missing_subtitles'],
    findingTypes: ['quality_upgrade', 'missing_subtitles'],
  },
  {
    id: 'gaps',
    category: 'Collection gaps',
    get title() {
      return i18nT('tools.opsStudio.videoPillars.gaps.title', {
        defaultValue: 'Collection Gaps',
      });
    },
    icon: '🧩',
    glow: '34, 197, 94',
    get tagline() {
      return i18nT('tools.opsStudio.videoPillars.gaps.tagline', {
        defaultValue: 'Missing episodes, unfinished franchises, a tidy wishlist',
      });
    },
    get description() {
      return i18nT('tools.opsStudio.videoPillars.gaps.description', {
        defaultValue:
          'Finds aired episodes of your shows with no file, franchises you started but have not finished, and wishlist rows for things you already own.',
      });
    },
    jobIds: ['missing_episodes', 'movie_collections', 'wishlist_audit'],
    findingTypes: ['missing_episodes', 'incomplete_collection', 'stale_wishlist'],
  },
  {
    id: 'metadata',
    category: 'Metadata',
    get title() {
      return i18nT('tools.opsStudio.videoPillars.metadata.title', {
        defaultValue: 'Metadata',
      });
    },
    icon: '🏷️',
    glow: '168, 85, 247',
    get tagline() {
      return i18nT('tools.opsStudio.videoPillars.metadata.tagline', {
        defaultValue: 'Summaries, genres, artwork and TMDB matches',
      });
    },
    get description() {
      return i18nT('tools.opsStudio.videoPillars.metadata.description', {
        defaultValue:
          'Finds movies missing a summary, genres, a poster or backdrop, or a TMDB match, fills them in from the metadata sources, and puts right titles matched to the wrong film.',
      });
    },
    jobIds: ['metadata_gaps', 'wrong_matches', 'media_info', 'loudness'],
    findingTypes: ['metadata_gap', 'wrong_match'],
  },
] as const;

export const VIDEO_PLAYBOOKS: readonly PlaybookPreset[] = [
  {
    id: 'checkup',
    get title() {
      return i18nT('tools.opsStudio.videoPlaybooks.checkup.title', {
        defaultValue: 'Full Library Check-Up',
      });
    },
    get subtitle() {
      return i18nT('tools.opsStudio.videoPlaybooks.checkup.subtitle', {
        defaultValue: 'Broken files, quality, missing episodes, metadata and duplicates',
      });
    },
    icon: '🛡️',
    jobIds: [
      'broken_files',
      'quality_upgrade',
      'missing_episodes',
      'metadata_gaps',
      'duplicate_movies',
    ],
  },
  {
    id: 'gaps',
    get title() {
      return i18nT('tools.opsStudio.videoPlaybooks.gaps.title', {
        defaultValue: 'Fill The Gaps',
      });
    },
    get subtitle() {
      return i18nT('tools.opsStudio.videoPlaybooks.gaps.subtitle', {
        defaultValue: 'Missing episodes, unfinished collections and subtitles',
      });
    },
    icon: '🧩',
    jobIds: ['missing_episodes', 'movie_collections', 'missing_subtitles'],
  },
  {
    id: 'files',
    get title() {
      return i18nT('tools.opsStudio.videoPlaybooks.files.title', {
        defaultValue: 'File Health',
      });
    },
    get subtitle() {
      return i18nT('tools.opsStudio.videoPlaybooks.files.subtitle', {
        defaultValue: 'Broken files, duplicate copies and names off your templates',
      });
    },
    icon: '🩺',
    jobIds: ['broken_files', 'duplicate_movies', 'naming_conformance'],
  },
  {
    id: 'tidy',
    get title() {
      return i18nT('tools.opsStudio.videoPlaybooks.tidy.title', {
        defaultValue: 'Tidy Up',
      });
    },
    get subtitle() {
      return i18nT('tools.opsStudio.videoPlaybooks.tidy.subtitle', {
        defaultValue: 'Stale wishlist rows, YouTube ghosts and watched movies',
      });
    },
    icon: '🧹',
    jobIds: ['wishlist_audit', 'youtube_ghosts', 'watched_cleanup'],
  },
] as const;

/** what differs between the two sides' simple mode. */
export interface StudioConfig {
  pillars: readonly StrategicPillar[];
  playbooks: readonly PlaybookPreset[];
  /** the album spotlight (music only: video findings aren't about albums) */
  spotlight: boolean;
  /** what lives in each triage bucket, in this side's words */
  safeHint: string;
  callHint: string;
  reviewHint: string;
}

export const STUDIO_CONFIG: Record<ToolsMedia, StudioConfig> = {
  music: {
    pillars: STRATEGIC_PILLARS,
    playbooks: PLAYBOOK_PRESETS,
    spotlight: true,
    get safeHint() {
      return i18nT('tools.opsStudio.hints.musicSafe', {
        defaultValue: 'These only write tags and data. No file is moved or deleted.',
      });
    },
    get callHint() {
      return i18nT('tools.opsStudio.hints.musicCall', {
        defaultValue:
          'Fixing these moves or removes files, starts downloads, or decides something only you should. Each one asks first.',
      });
    },
    get reviewHint() {
      return i18nT('tools.opsStudio.hints.musicReview', {
        defaultValue: 'Reported for you to look at. There is no automatic fix.',
      });
    },
  },
  video: {
    pillars: VIDEO_PILLARS,
    playbooks: VIDEO_PLAYBOOKS,
    spotlight: false,
    get safeHint() {
      return i18nT('tools.opsStudio.hints.videoSafe', {
        defaultValue: "These only change SoulSync's own data. Nothing on disk, nothing downloaded.",
      });
    },
    get callHint() {
      return i18nT('tools.opsStudio.hints.videoCall', {
        defaultValue: 'Fixing these renames or recycles files, or starts downloads, so look first.',
      });
    },
    get reviewHint() {
      return i18nT('tools.opsStudio.hints.videoReview', {
        defaultValue: 'Reported for you to look at. There is no automatic fix.',
      });
    },
  },
};

/** one bucket of the triage: the types in it, biggest first. */
export interface TriageBucket {
  count: number;
  types: Array<{ type: string; label: string; count: number }>;
}

/**
 * sort every pending type into the bucket its fix belongs to. pure, so the
 * buckets the cards show are pinned by tests.
 */
export function triageBuckets(
  groups: readonly FindingGroup[],
  infoOf: (findingType: string) => FindingTypeInfo | undefined,
): { safe: TriageBucket; call: TriageBucket; review: TriageBucket } {
  const empty = (): TriageBucket => ({ count: 0, types: [] });
  const out = { safe: empty(), call: empty(), review: empty() };
  for (const group of groups) {
    const count = Math.max(0, group.pending || 0);
    if (count <= 0) continue;
    const info = infoOf(group.finding_type);
    const bucket = isSafeType(info) ? out.safe : info?.fixable ? out.call : out.review;
    bucket.count += count;
    bucket.types.push({
      type: group.finding_type,
      label: info?.label || group.finding_type.replace(/_/g, ' '),
      count,
    });
  }
  for (const bucket of Object.values(out)) bucket.types.sort((a, b) => b.count - a.count);
  return out;
}

export interface OperationsStudioProps {
  jobs: RepairJob[] | null;
  progress: Record<string, RepairJobProgress>;
  onChanged: () => void;
  onShowFindings: (jobId: string, options?: { severity?: string; findingType?: string }) => void;
  /** an area's "Job settings": scroll to that family in the job list */
  onShowFamily: (category?: string) => void;
}

function PlayIcon() {
  return (
    <svg width="13" height="13" viewBox="0 0 24 24" fill="currentColor" aria-hidden="true">
      <path d="M7 4.5v15l13-7.5z" />
    </svg>
  );
}

export function OperationsStudio({
  jobs,
  progress,
  onChanged,
  onShowFindings,
  onShowFamily,
}: OperationsStudioProps) {
  const { t } = useTranslation();
  const media = useToolsMedia();
  const config = STUDIO_CONFIG[media];
  const [runningPlaybook, setRunningPlaybook] = useState<string | null>(null);
  const [runningPillar, setRunningPillar] = useState<string | null>(null);
  const [groups, setGroups] = useState<FindingGroup[]>([]);

  const loadData = useCallback(async () => {
    try {
      setGroups((await fetchFindingGroups()) || []);
    } catch {
      // the areas show no counts; everything else still works
    }
  }, []);

  useEffect(() => {
    void loadData();
  }, [loadData, jobs]);

  // G16-4: another library picked in the header; its findings, not these
  useEffect(() => {
    const switched = () => void loadData();
    window.addEventListener(SHELL_LIBRARY_SCOPE_CHANGED_EVENT, switched);
    return () => window.removeEventListener(SHELL_LIBRARY_SCOPE_CHANGED_EVENT, switched);
  }, [loadData]);

  const jobMap = useMemo(() => {
    const map = new Map<string, RepairJob>();
    for (const job of jobs || []) {
      map.set(job.job_id, job);
    }
    return map;
  }, [jobs]);

  // Active running job for the "running now" strip
  const activeRunningJob = useMemo(() => {
    for (const job of jobs || []) {
      if (job.is_running || progress[job.job_id]?.status === 'running') {
        return {
          job,
          prog: progress[job.job_id],
        };
      }
    }
    return null;
  }, [jobs, progress]);

  const openType = useCallback(
    (findingType: string) => onShowFindings('', { findingType }),
    [onShowFindings],
  );

  const handleStopSingleJob = useCallback(
    async (jobId: string) => {
      try {
        await stopRepairJob(jobId);
        toast(t('tools.opsStudio.toast.stopping', { defaultValue: 'Stopping the job' }), 'info');
        setTimeout(onChanged, 800);
      } catch {
        toast(
          t('tools.opsStudio.toast.stopFailed', { defaultValue: 'Could not stop the job' }),
          'error',
        );
      }
    },
    [onChanged, t],
  );

  const runJobSequence = useCallback(
    async (jobIds: readonly string[], label: string) => {
      const activeTargets = jobIds
        .map((id) => jobMap.get(id))
        .filter((j): j is RepairJob => Boolean(j));

      if (activeTargets.length === 0) {
        toast(
          t('tools.opsStudio.toast.noJobs', {
            defaultValue: 'No jobs found for {{label}}',
            label,
          }),
          'info',
        );
        return;
      }

      for (const target of activeTargets) {
        try {
          await runRepairJob(target.job_id);
        } catch {
          // Continue with next job
        }
      }

      toast(
        t('tools.opsStudio.toast.queued', {
          label,
          count: activeTargets.length,
          defaultValue_one: '{{label}}: {{count}} job queued',
          defaultValue_other: '{{label}}: {{count}} jobs queued',
        }),
        'success',
      );
      setTimeout(onChanged, 800);
    },
    [jobMap, onChanged, t],
  );

  const handlePlaybookRun = useCallback(
    async (playbook: PlaybookPreset) => {
      setRunningPlaybook(playbook.id);
      try {
        await runJobSequence(playbook.jobIds, playbook.title);
      } finally {
        setTimeout(() => setRunningPlaybook(null), 1500);
      }
    },
    [runJobSequence],
  );

  const handlePillarScan = useCallback(
    async (pillar: StrategicPillar) => {
      setRunningPillar(pillar.id);
      try {
        await runJobSequence(pillar.jobIds, pillar.title);
      } finally {
        setTimeout(() => setRunningPillar(null), 1500);
      }
    },
    [runJobSequence],
  );

  const handlePillarAutopilotToggle = useCallback(
    async (pillar: StrategicPillar, enable: boolean) => {
      const targets = pillar.jobIds
        .map((id) => jobMap.get(id))
        .filter((j): j is RepairJob => Boolean(j));

      try {
        for (const target of targets) {
          await setRepairJobEnabled(target.job_id, enable);
        }
        toast(
          enable
            ? t('tools.opsStudio.toast.pillarOn', {
                defaultValue: '{{title}} now runs on its schedule',
                title: pillar.title,
              })
            : t('tools.opsStudio.toast.pillarOff', {
                defaultValue: '{{title}} is off its schedule',
                title: pillar.title,
              }),
          'success',
        );
        onChanged();
      } catch {
        toast(
          t('tools.opsStudio.toast.scheduleFailed', {
            defaultValue: 'Could not change the schedule',
          }),
          'error',
        );
      }
    },
    [jobMap, onChanged, t],
  );

  return (
    <div className="operations-studio" data-studio-media={media}>
      {/* ── Running now ────────────────────────────────────────────────── */}
      {activeRunningJob ? (
        <div className="operations-live-hud" role="status" aria-live="polite">
          <div className="operations-live-hud-head">
            <span className="operations-live-hud-dot" aria-hidden="true" />
            <div className="operations-live-hud-title-wrap">
              <h6 className="operations-live-hud-name">{activeRunningJob.job.display_name}</h6>
              <span className="operations-live-hud-phase">
                <span className="operations-live-hud-badge">
                  {t('tools.opsStudio.runningNow', { defaultValue: 'Running now' })}
                </span>
                {activeRunningJob.prog?.phase ? ` · ${activeRunningJob.prog.phase}` : ''}
              </span>
            </div>
            <button
              type="button"
              className="operations-live-hud-stop-btn"
              onClick={() => void handleStopSingleJob(activeRunningJob.job.job_id)}
              title={t('tools.opsStudio.stopTitle', {
                defaultValue: 'Stop {{name}}',
                name: activeRunningJob.job.display_name,
              })}
            >
              {t('tools.opsStudio.stop', { defaultValue: 'Stop' })}
            </button>
          </div>
          {typeof activeRunningJob.prog?.progress === 'number' &&
          activeRunningJob.prog.progress > 0 ? (
            <div className="operations-live-hud-bar-track">
              <div
                className="operations-live-hud-bar-fill"
                style={{ width: `${Math.min(100, Math.max(3, activeRunningJob.prog.progress))}%` }}
              />
            </div>
          ) : null}
        </div>
      ) : null}

      {/* ── Checks ─────────────────────────────────────────────────────── */}
      <section className="operations-playbooks-section">
        <div className="tools-section-head">
          <h3 className="tools-section-title">
            {t('tools.opsStudio.checksTitle', { defaultValue: 'Run a check' })}
          </h3>
          <span className="tools-section-blurb">
            {t('tools.opsStudio.checksBlurb', {
              defaultValue:
                'Each one queues a handful of jobs together. What they find lands on Findings.',
            })}
          </span>
        </div>

        <div className="operations-playbooks-grid">
          {config.playbooks.map((playbook) => {
            const isRunning = runningPlaybook === playbook.id;
            return (
              <button
                type="button"
                key={playbook.id}
                className={`operations-playbook-card ${isRunning ? 'running' : ''}`}
                disabled={isRunning}
                onClick={() => void handlePlaybookRun(playbook)}
                title={t('tools.opsStudio.playbookRunTitle', {
                  defaultValue: 'Run {{title}}',
                  title: playbook.title,
                })}
              >
                <span className="operations-playbook-name">{playbook.title}</span>
                <span className="operations-playbook-desc">{playbook.subtitle}</span>
                <span className="operations-playbook-cta">
                  {isRunning ? (
                    t('tools.opsStudio.queuing', { defaultValue: 'Queuing…' })
                  ) : (
                    <>
                      <PlayIcon /> {t('tools.opsStudio.run', { defaultValue: 'Run' })}
                    </>
                  )}
                </span>
              </button>
            );
          })}
        </div>
      </section>

      {/* ── Areas ──────────────────────────────────────────────────────── */}
      <section className="operations-pillars-section">
        <div className="tools-section-head">
          <h3 className="tools-section-title">
            {t('tools.opsStudio.areasTitle', { defaultValue: 'Areas' })}
          </h3>
          <span className="tools-section-blurb">
            {t('tools.opsStudio.areasBlurb', {
              defaultValue:
                'The jobs grouped by what they look after. Put an area on its schedule, or run all of its jobs now, scheduled or not.',
            })}
          </span>
        </div>

        <div className="operations-pillars-grid">
          {config.pillars.map((pillar) => {
            const pillarJobs = pillar.jobIds
              .map((id) => jobMap.get(id))
              .filter((j): j is RepairJob => Boolean(j));

            const isRunning =
              runningPillar === pillar.id ||
              pillarJobs.some((j) => j.is_running || progress[j.job_id]?.status === 'running');

            const openFindings = groups
              .filter((g) => pillar.findingTypes.includes(g.finding_type))
              .reduce((sum, g) => sum + Math.max(0, g.pending || 0), 0);

            const allEnabled = pillarJobs.length > 0 && pillarJobs.every((j) => j.enabled);
            const enabledCount = pillarJobs.filter((j) => j.enabled).length;
            // the biggest open type in this area is where its count goes
            const topType = groups
              .filter((g) => pillar.findingTypes.includes(g.finding_type) && (g.pending || 0) > 0)
              .sort((a, b) => (b.pending || 0) - (a.pending || 0))[0]?.finding_type;
            const jobNames =
              pillarJobs
                .map((j) => j.display_name)
                .slice(0, 3)
                .join(', ') +
              (pillarJobs.length > 3
                ? ' ' +
                  t('tools.opsStudio.moreJobs', {
                    count: pillarJobs.length - 3,
                    defaultValue: '+{{count}} more',
                  })
                : '');

            return (
              <div
                className={`operations-pillar-card ${isRunning ? 'running' : ''}`}
                key={pillar.id}
              >
                <div className="operations-pillar-head-info">
                  <h6 className="operations-pillar-name">{pillar.title}</h6>
                  <span className="operations-pillar-tagline" title={pillar.description}>
                    {pillar.tagline}
                  </span>
                  <span className="operations-pillar-subjob-hint">
                    {jobNames}
                    {jobNames ? ' · ' : ''}
                    <button
                      type="button"
                      className="operations-pillar-inspect-link"
                      onClick={() => onShowFamily(pillar.category)}
                      title={t('tools.opsStudio.jobSettingsTitle', {
                        defaultValue: "See each job's schedule and settings below",
                      })}
                    >
                      {t('tools.opsStudio.jobSettings', { defaultValue: 'Job settings' })}
                    </button>
                  </span>
                </div>

                <div className="operations-pillar-stat">
                  <span className="operations-pillar-stat-val">
                    {isRunning
                      ? t('tools.opsStudio.checking', { defaultValue: 'Checking' })
                      : t('tools.opsStudio.onScheduleCount', {
                          defaultValue: '{{enabled}} of {{total}} on schedule',
                          enabled: enabledCount,
                          total: pillarJobs.length,
                        })}
                  </span>
                </div>

                <div className="operations-pillar-stat">
                  {openFindings > 0 ? (
                    <button
                      type="button"
                      className="operations-pillar-findings-badge"
                      title={t('tools.opsStudio.seeFindings', {
                        defaultValue: 'See these findings',
                      })}
                      onClick={() => {
                        if (topType) {
                          openType(topType);
                          return;
                        }
                        const firstWithFindings = pillarJobs.find(
                          (j) => repairJobBadge(j).kind === 'pending',
                        );
                        onShowFindings(firstWithFindings?.job_id || '');
                      }}
                    >
                      {t('tools.opsStudio.openCount', {
                        count: openFindings,
                        formatted: openFindings.toLocaleString(),
                        defaultValue: '{{formatted}} open',
                      })}
                    </button>
                  ) : (
                    <span className="operations-pillar-stat-val">
                      {t('tools.opsStudio.clean', { defaultValue: 'Clean' })}
                    </span>
                  )}
                </div>

                <label
                  className="operations-pillar-autopilot"
                  title={
                    allEnabled
                      ? t('tools.opsStudio.scheduleOffToggleTitle', {
                          defaultValue: 'Take every job in this area off its schedule',
                        })
                      : t('tools.opsStudio.scheduleOnToggleTitle', {
                          defaultValue: 'Put every job in this area on its schedule',
                        })
                  }
                >
                  <input
                    type="checkbox"
                    checked={allEnabled}
                    onChange={(e) => void handlePillarAutopilotToggle(pillar, e.target.checked)}
                  />
                  <span className="repair-toggle-slider small" />
                  <span className="operations-pillar-autopilot-label">
                    {allEnabled
                      ? t('tools.opsStudio.onSchedule', { defaultValue: 'On schedule' })
                      : t('tools.opsStudio.offSchedule', { defaultValue: 'Off schedule' })}
                  </span>
                </label>

                <button
                  type="button"
                  className="operations-pillar-scan-btn"
                  disabled={isRunning}
                  onClick={() => void handlePillarScan(pillar)}
                  title={t('tools.opsStudio.runAreaTitle', {
                    defaultValue: 'Run every job in {{title}} now, scheduled or not',
                    title: pillar.title,
                  })}
                >
                  {isRunning
                    ? t('tools.opsStudio.checkingEllipsis', { defaultValue: 'Checking…' })
                    : t('tools.opsStudio.checkNow', { defaultValue: 'Check now' })}
                </button>
              </div>
            );
          })}
        </div>
      </section>
    </div>
  );
}
