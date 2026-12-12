/**
 * Downloads > Policies (#2415): centralized rules governing download behaviour
 * before, during, and after a download, with clear Shared, Music, Video, and
 * Audiobooks scopes.
 *
 * Every scope stays mounted (`hidden={scope !== '...'}`) so unsaved edits
 * survive switching and Settings Search / Settings Key Guard find every field.
 */

import { useEffect, useSyncExternalStore } from 'react';

import { useSidesOff } from '@/platform/features';

import type { SettingsStore } from '../../settings-store';

import { KindSwitch } from '../../kinds';
import { nav } from '../../nav';
import { Btn, Card, KindBar, KindSay, Note, Row, Tag } from '../../ui';
import s from '../../ui/settings.module.css';
import { GamesDownloadPolicies, gamesSettingsStore } from '../games-settings';
import {
  AudiobookSeedingPolicies,
  AudiobookUsenetPolicy,
  MusicSeedingPolicies,
  MusicUsenetPolicy,
  TorrentSafetyPolicies,
} from '../source-panels-more';
import { useVideoDownloads, videoDownloads } from '../video-downloads';
import { VideoSeedingGoals, VideoUsenetBlocks } from '../video-source-blocks';
import { MusicBehaviour, VideoBehaviour } from './behaviour-view';
import { ApprovalCard } from './lazy-approval-card';

export type PolicyScope = 'shared' | 'music' | 'video' | 'audiobooks' | 'games';

const SCOPE_HINT: Record<PolicyScope, string> = {
  shared: 'Shared torrent safety rules, and what each kind of download does side by side.',
  music: 'How music downloads run, retry, seed, and clean up. Saves with the page.',
  video:
    'How movie and TV downloads fail over, seed (with per-indexer rules), and clean up. Saves at once.',
  audiobooks:
    'Seeding, retention, and post-import cleanup rules for Audiobooks. Saves with the page.',
  games: 'Seeding, cartridge-set cleanup, and DAT hash-verification policies for Games.',
};

function formatSeedGoal(ratio: unknown, hours: unknown, mode: unknown): string {
  const r = Number(ratio || 0);
  const h = Number(hours || 0);
  if (!r && !h) return 'Seed forever';
  const parts: string[] = [];
  if (r > 0) parts.push(`ratio ${r}`);
  if (h > 0) parts.push(`${h}h`);
  const by = mode === 'client' ? 'client' : 'SoulSync';
  return `${parts.join(' or ')} (${by})`;
}

function formatUsenetCleanup(mode: unknown): string {
  const v = typeof mode === 'string' ? mode : 'off';
  if (v === 'history') return 'Remove history';
  if (v === 'files') return 'Remove history & files';
  return 'Leave in client';
}

export function PoliciesView({
  store,
  scope,
  onScopeChange,
}: {
  store: SettingsStore;
  scope: PolicyScope;
  onScopeChange: (next: PolicyScope) => void;
}) {
  const settings = useSyncExternalStore(store.subscribe, () => store.getState().settings);
  const { config: videoCfg } = useVideoDownloads();
  const gamesSnap = useSyncExternalStore(
    gamesSettingsStore.subscribe,
    gamesSettingsStore.get,
    gamesSettingsStore.get,
  );

  useEffect(() => {
    void videoDownloads.load();
    if (!gamesSnap.loaded && !gamesSnap.loading) void gamesSettingsStore.load();
  }, [gamesSnap.loaded, gamesSnap.loading]);

  const gamesAcq = gamesSnap.setup?.acquisition;

  const tc = (settings.torrent_client || {}) as Record<string, unknown>;
  const uc = (settings.usenet_client || {}) as Record<string, unknown>;
  const ab = (settings.audiobooks || {}) as Record<string, unknown>;
  const pp = (settings.post_processing || {}) as Record<string, unknown>;

  const abTol = Math.round(
    (typeof ab.completeness_tolerance === 'number' ? ab.completeness_tolerance : 0.92) * 100,
  );
  const abStaging = typeof ab.staging_days === 'number' ? ab.staging_days : 7;

  const videoOverrideCount = Object.keys(
    (videoCfg?.seed_overrides as Record<string, unknown> | undefined) || {},
  ).length;

  const off = useSidesOff();
  const everyKind: Array<{
    key: PolicyScope;
    label: string;
    seeding: string;
    cleanup: string;
    retries: string;
  }> = [
    {
      key: 'music',
      label: 'Music',
      seeding: formatSeedGoal(tc.seed_ratio_goal, tc.seed_time_goal_hours, tc.seed_mode),
      cleanup: formatUsenetCleanup(uc.remove_completed),
      retries:
        pp.retry_next_candidate_on_mismatch === false ? 'Fail on mismatch' : 'Retry next candidate',
    },
    {
      key: 'video',
      label: 'Movies & TV',
      seeding:
        formatSeedGoal(
          videoCfg?.seed_ratio_goal,
          videoCfg?.seed_time_goal_hours,
          videoCfg?.seed_mode,
        ) + (videoOverrideCount ? ` + ${videoOverrideCount} indexer rules` : ''),
      cleanup: formatUsenetCleanup(videoCfg?.usenet_remove_completed),
      retries:
        videoCfg?.redownload_failed === false
          ? 'Stop on failed download'
          : 'Auto-grab next release',
    },
    {
      key: 'audiobooks',
      label: 'Audiobooks',
      seeding: formatSeedGoal(ab.seed_ratio_goal, ab.seed_time_goal_hours, ab.seed_mode),
      cleanup: formatUsenetCleanup(ab.usenet_remove_completed),
      retries: `Stage short books (${abTol}% / ${abStaging}d)`,
    },
    {
      key: 'games',
      label: 'Games',
      seeding: formatSeedGoal(
        gamesAcq?.seed_ratio_goal,
        gamesAcq?.seed_time_goal_hours,
        'soulsync',
      ),
      cleanup:
        gamesAcq?.auto_clear_extracted_sets === false
          ? 'Keep set archive'
          : 'Clear set after extract',
      retries: 'DAT hash-verify & auto-retry',
    },
  ];
  const summaryRows = everyKind.filter((row) => !off.includes(row.key));

  return (
    <>
      <KindBar>
        <KindSwitch
          id="stg-behaviour-kind"
          label="Which downloads these policies are for"
          value={scope}
          options={[
            { value: 'shared', label: 'Shared' },
            { value: 'music', label: 'Music' },
            { value: 'video', label: 'Video' },
            { value: 'audiobooks', label: 'Audiobooks' },
            { value: 'games', label: 'Games' },
          ]}
          panel={(value) => `stg-behaviour-${value}`}
          onChange={(next) => onScopeChange(next as PolicyScope)}
        />
        <KindSay>{SCOPE_HINT[scope]}</KindSay>
      </KindBar>

      {/* Shared defaults & cross-media policy matrix */}
      <div
        id="stg-behaviour-shared"
        role="tabpanel"
        aria-label="Shared policies"
        hidden={scope !== 'shared'}
      >
        <div className={s.cards}>
          <Card
            title="Release selection and stalled torrents"
            hint="Default torrent safety rules before and during a download"
          >
            <TorrentSafetyPolicies store={store} />
            <Row
              label="Auto-start added torrents"
              help="Configured per torrent client instance (qBittorrent) so each client can keep its own start behaviour."
            >
              <Btn small kind="ghost" onClick={() => nav.go('downloads', 'clients')}>
                Manage in Clients
              </Btn>
            </Row>
          </Card>

          <Card
            title="Policy summary by media type"
            hint="Click any media type to adjust its seeding, post-import cleanup, or retry policies"
          >
            <div className={s.dlPolicyMatrix}>
              {summaryRows.map((row) => (
                <div key={row.key} className={s.dlPolicyRow}>
                  <div className={s.dlPolicyMedia}>
                    <strong>{row.label}</strong>
                  </div>
                  <div className={s.dlPolicyCol}>
                    <span className={s.dlEffLabel}>Seeding</span>
                    <span>{row.seeding}</span>
                  </div>
                  <div className={s.dlPolicyCol}>
                    <span className={s.dlEffLabel}>Usenet cleanup</span>
                    <span>{row.cleanup}</span>
                  </div>
                  <div className={s.dlPolicyCol}>
                    <span className={s.dlEffLabel}>Failure / staging</span>
                    <span>{row.retries}</span>
                  </div>
                  <div>
                    <Btn small kind="ghost" onClick={() => onScopeChange(row.key)}>
                      Edit
                    </Btn>
                  </div>
                </div>
              ))}
            </div>
          </Card>
        </div>
      </div>

      {/* Music policies */}
      <div id="stg-behaviour-music" role="tabpanel" aria-label="Music" hidden={scope !== 'music'}>
        <div className={s.cards}>
          <MusicBehaviour store={store} />
          <ApprovalCard store={store} scope="music" />
          <Card
            title="Music torrent seeding and retention"
            hint="When completed music torrents are released from your client (imported library files are never touched)"
          >
            <MusicSeedingPolicies store={store} />
          </Card>
          <Card
            title="Music Usenet cleanup"
            hint="What happens to a completed music NZB job after import"
          >
            <MusicUsenetPolicy store={store} />
          </Card>
        </div>
      </div>

      {/* Video policies */}
      <div
        id="stg-behaviour-video"
        role="tabpanel"
        aria-label="Video"
        data-kind="video"
        hidden={scope !== 'video'}
      >
        <div className={s.cards}>
          <VideoBehaviour />
          <ApprovalCard store={store} scope="video" />
          <Card
            title="Video torrent seeding and per-indexer goals"
            hint="Global video seed goals plus tracker-specific ratio, hours, and season-pack overrides. Saves at once."
          >
            <VideoSeedingGoals />
          </Card>
          <Card
            title="Video Usenet cleanup"
            hint="What happens to a completed movie or TV NZB job after import. Saves at once."
          >
            <VideoUsenetBlocks />
          </Card>
        </div>
      </div>

      {/* Audiobooks policies */}
      <div
        id="stg-behaviour-audiobooks"
        role="tabpanel"
        aria-label="Audiobooks"
        data-kind="audiobooks"
        hidden={scope !== 'audiobooks'}
      >
        <div className={s.cards}>
          <ApprovalCard store={store} scope="audiobooks" />
          <Card
            title="Audiobook torrent seeding and retention"
            hint="Dedicated seeding rules for audiobook downloads, separate from Music and Video"
          >
            <div className={s.cardPad}>
              <Note info>
                <strong>Private tracker friendly:</strong> Leaving ratio and hours at{' '}
                <strong>0</strong> keeps audiobook torrents seeding indefinitely so private
                trackers&apos; ratio and hit-and-run rules are always respected.
              </Note>
            </div>
            <AudiobookSeedingPolicies store={store} />
          </Card>
          <Card
            title="Audiobook Usenet cleanup"
            hint="What happens to a completed audiobook NZB job after import"
          >
            <AudiobookUsenetPolicy store={store} />
          </Card>
          <Card
            title="Audiobook completeness and staging"
            hint="Configured under Library > Import and files > Audiobooks"
          >
            <Row
              label="Current import thresholds"
              help={`Import when runtime reaches ${abTol}% · Give up on short books after ${abStaging} days · ${ab.remove_owned_from_wishlist ? 'Remove owned books from wishlist' : 'Keep owned books on wishlist'}`}
            >
              <Tag>Library setting</Tag>
              <Btn
                small
                kind="ghost"
                onClick={() => nav.go('library', 'import', { kind: 'audiobooks' })}
              >
                Open Import &amp; files
              </Btn>
            </Row>
          </Card>
        </div>
      </div>

      {/* Games policies */}
      <div
        id="stg-behaviour-games"
        role="tabpanel"
        aria-label="Games"
        data-kind="games"
        hidden={scope !== 'games'}
      >
        <GamesDownloadPolicies open={scope === 'games'} />
      </div>
    </>
  );
}
