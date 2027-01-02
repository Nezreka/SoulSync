/**
 * Downloads > Policies (#2415): centralized rules governing download behaviour
 * before, during, and after a download, with clear Shared, Music, Video, and
 * Audiobooks scopes.
 *
 * Every scope stays mounted (`hidden={scope !== '...'}`) so unsaved edits
 * survive switching and Settings Search / Settings Key Guard find every field.
 */

import { useEffect, useSyncExternalStore } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';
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
  UsenetSafetyPolicies,
} from '../source-panels-more';
import { useVideoDownloads, videoDownloads } from '../video-downloads';
import { VideoSeedingGoals, VideoUsenetBlocks } from '../video-source-blocks';
import { MusicBehaviour, VideoBehaviour } from './behaviour-view';
import { ApprovalCard } from './lazy-approval-card';

export type PolicyScope = 'shared' | 'music' | 'video' | 'audiobooks' | 'games';

const SCOPE_HINT: Record<PolicyScope, string> = {
  get shared() {
    return i18nT('settings.downloads.policies.scopeHintShared', {
      defaultValue:
        'Shared safety rules for downloads, and what each kind of download does side by side.',
    });
  },
  get music() {
    return i18nT('settings.downloads.policies.scopeHintMusic', {
      defaultValue: 'How music downloads run, retry, seed, and clean up. Saves with the page.',
    });
  },
  get video() {
    return i18nT('settings.downloads.policies.scopeHintVideo', {
      defaultValue:
        'How movie and TV downloads fail over, seed (with per-indexer rules), and clean up. Saves at once.',
    });
  },
  get audiobooks() {
    return i18nT('settings.downloads.policies.scopeHintAudiobooks', {
      defaultValue:
        'Seeding, retention, and post-import cleanup rules for Audiobooks. Saves with the page.',
    });
  },
  get games() {
    return i18nT('settings.downloads.policies.scopeHintGames', {
      defaultValue: 'Seeding, cartridge-set cleanup, and DAT hash-verification policies for Games.',
    });
  },
};

function formatSeedGoal(ratio: unknown, hours: unknown, mode: unknown): string {
  const r = Number(ratio || 0);
  const h = Number(hours || 0);
  if (!r && !h) {
    return i18nT('settings.downloads.policies.seedForever', { defaultValue: 'Seed forever' });
  }
  const parts: string[] = [];
  if (r > 0) {
    parts.push(
      i18nT('settings.downloads.policies.seedRatio', {
        defaultValue: 'ratio {{ratio}}',
        ratio: r,
      }),
    );
  }
  if (h > 0) {
    parts.push(
      i18nT('settings.downloads.policies.seedHours', {
        defaultValue: '{{hours}}h',
        hours: h,
      }),
    );
  }
  const joined =
    parts.length > 1
      ? i18nT('settings.downloads.policies.seedOr', {
          defaultValue: '{{a}} or {{b}}',
          a: parts[0] ?? '',
          b: parts[1] ?? '',
        })
      : (parts[0] ?? '');
  const by =
    mode === 'client'
      ? i18nT('settings.downloads.policies.seedByClient', { defaultValue: 'client' })
      : 'SoulSync';
  return i18nT('settings.downloads.policies.seedGoal', {
    defaultValue: '{{goal}} ({{by}})',
    goal: joined,
    by,
  });
}

function formatUsenetCleanup(mode: unknown): string {
  const v = typeof mode === 'string' ? mode : 'off';
  if (v === 'history') {
    return i18nT('settings.downloads.policies.cleanupRemoveHistory', {
      defaultValue: 'Remove history',
    });
  }
  if (v === 'files') {
    return i18nT('settings.downloads.policies.cleanupRemoveHistoryFiles', {
      defaultValue: 'Remove history & files',
    });
  }
  return i18nT('settings.downloads.policies.cleanupLeaveInClient', {
    defaultValue: 'Leave in client',
  });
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
  const { t } = useTranslation();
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

  const videoSeedGoal = formatSeedGoal(
    videoCfg?.seed_ratio_goal,
    videoCfg?.seed_time_goal_hours,
    videoCfg?.seed_mode,
  );

  const wishlistNote = ab.remove_owned_from_wishlist
    ? t('settings.downloads.policies.wishlistRemoveOwned', {
        defaultValue: 'Remove owned books from wishlist',
      })
    : t('settings.downloads.policies.wishlistKeepOwned', {
        defaultValue: 'Keep owned books on wishlist',
      });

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
      label: t('settings.downloads.policies.scopeMusic', { defaultValue: 'Music' }),
      seeding: formatSeedGoal(tc.seed_ratio_goal, tc.seed_time_goal_hours, tc.seed_mode),
      cleanup: formatUsenetCleanup(uc.remove_completed),
      retries:
        pp.retry_next_candidate_on_mismatch === false
          ? t('settings.downloads.policies.retryFailOnMismatch', {
              defaultValue: 'Fail on mismatch',
            })
          : t('settings.downloads.policies.retryNextCandidate', {
              defaultValue: 'Retry next candidate',
            }),
    },
    {
      key: 'video',
      label: t('settings.downloads.policies.mediaMoviesTv', { defaultValue: 'Movies & TV' }),
      seeding: videoOverrideCount
        ? t('settings.downloads.policies.seedWithIndexerRules', {
            defaultValue: '{{goal}} + {{count}} indexer rules',
            goal: videoSeedGoal,
            count: videoOverrideCount,
          })
        : videoSeedGoal,
      cleanup: formatUsenetCleanup(videoCfg?.usenet_remove_completed),
      retries:
        videoCfg?.redownload_failed === false
          ? t('settings.downloads.policies.retryStopOnFailed', {
              defaultValue: 'Stop on failed download',
            })
          : t('settings.downloads.policies.retryAutoGrabNext', {
              defaultValue: 'Auto-grab next release',
            }),
    },
    {
      key: 'audiobooks',
      label: t('settings.downloads.policies.scopeAudiobooks', { defaultValue: 'Audiobooks' }),
      seeding: formatSeedGoal(ab.seed_ratio_goal, ab.seed_time_goal_hours, ab.seed_mode),
      cleanup: formatUsenetCleanup(ab.usenet_remove_completed),
      retries: t('settings.downloads.policies.stageShortBooks', {
        defaultValue: 'Stage short books ({{percent}}% / {{days}}d)',
        percent: abTol,
        days: abStaging,
      }),
    },
    {
      key: 'games',
      label: t('settings.downloads.policies.scopeGames', { defaultValue: 'Games' }),
      seeding: formatSeedGoal(
        gamesAcq?.seed_ratio_goal,
        gamesAcq?.seed_time_goal_hours,
        'soulsync',
      ),
      cleanup:
        gamesAcq?.auto_clear_extracted_sets === false
          ? t('settings.downloads.policies.gamesKeepSetArchive', {
              defaultValue: 'Keep set archive',
            })
          : t('settings.downloads.policies.gamesClearSetAfterExtract', {
              defaultValue: 'Clear set after extract',
            }),
      retries: t('settings.downloads.policies.gamesDatHashVerify', {
        defaultValue: 'DAT hash-verify & auto-retry',
      }),
    },
  ];
  const summaryRows = everyKind.filter((row) => !off.includes(row.key));

  return (
    <>
      <KindBar>
        <KindSwitch
          id="stg-behaviour-kind"
          label={t('settings.downloads.policies.scopeSwitchLabel', {
            defaultValue: 'Which downloads these policies are for',
          })}
          value={scope}
          options={[
            {
              value: 'shared',
              label: t('settings.downloads.policies.scopeShared', { defaultValue: 'Shared' }),
            },
            {
              value: 'music',
              label: t('settings.downloads.policies.scopeMusic', { defaultValue: 'Music' }),
            },
            {
              value: 'video',
              label: t('settings.downloads.policies.scopeVideo', { defaultValue: 'Video' }),
            },
            {
              value: 'audiobooks',
              label: t('settings.downloads.policies.scopeAudiobooks', {
                defaultValue: 'Audiobooks',
              }),
            },
            {
              value: 'games',
              label: t('settings.downloads.policies.scopeGames', { defaultValue: 'Games' }),
            },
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
        aria-label={t('settings.downloads.policies.ariaSharedPolicies', {
          defaultValue: 'Shared policies',
        })}
        hidden={scope !== 'shared'}
      >
        <div className={s.cards}>
          <Card
            title={t('settings.downloads.policies.releaseSelectionTitle', {
              defaultValue: 'Release selection and stalled downloads',
            })}
            hint={t('settings.downloads.policies.releaseSelectionHint', {
              defaultValue: 'Default safety rules before and during a download',
            })}
          >
            <TorrentSafetyPolicies store={store} />
            <UsenetSafetyPolicies store={store} />
            <Row
              label={t('settings.downloads.policies.autoStartTorrentsLabel', {
                defaultValue: 'Auto-start added torrents',
              })}
              help={t('settings.downloads.policies.autoStartTorrentsHelp', {
                defaultValue:
                  'Configured per torrent client instance (qBittorrent) so each client can keep its own start behaviour.',
              })}
            >
              <Btn small kind="ghost" onClick={() => nav.go('downloads', 'clients')}>
                {t('settings.downloads.policies.manageInClients', {
                  defaultValue: 'Manage in Clients',
                })}
              </Btn>
            </Row>
          </Card>

          <Card
            title={t('settings.downloads.policies.policySummaryTitle', {
              defaultValue: 'Policy summary by media type',
            })}
            hint={t('settings.downloads.policies.policySummaryHint', {
              defaultValue:
                'Click any media type to adjust its seeding, post-import cleanup, or retry policies',
            })}
          >
            <div className={s.dlPolicyMatrix}>
              {summaryRows.map((row) => (
                <div key={row.key} className={s.dlPolicyRow}>
                  <div className={s.dlPolicyMedia}>
                    <strong>{row.label}</strong>
                  </div>
                  <div className={s.dlPolicyCol}>
                    <span className={s.dlEffLabel}>
                      {t('settings.downloads.policies.colSeeding', { defaultValue: 'Seeding' })}
                    </span>
                    <span>{row.seeding}</span>
                  </div>
                  <div className={s.dlPolicyCol}>
                    <span className={s.dlEffLabel}>
                      {t('settings.downloads.policies.colUsenetCleanup', {
                        defaultValue: 'Usenet cleanup',
                      })}
                    </span>
                    <span>{row.cleanup}</span>
                  </div>
                  <div className={s.dlPolicyCol}>
                    <span className={s.dlEffLabel}>
                      {t('settings.downloads.policies.colFailureStaging', {
                        defaultValue: 'Failure / staging',
                      })}
                    </span>
                    <span>{row.retries}</span>
                  </div>
                  <div>
                    <Btn small kind="ghost" onClick={() => onScopeChange(row.key)}>
                      {t('settings.downloads.policies.btnEdit', { defaultValue: 'Edit' })}
                    </Btn>
                  </div>
                </div>
              ))}
            </div>
          </Card>
        </div>
      </div>

      {/* Music policies */}
      <div
        id="stg-behaviour-music"
        role="tabpanel"
        aria-label={t('settings.downloads.policies.scopeMusic', { defaultValue: 'Music' })}
        hidden={scope !== 'music'}
      >
        <div className={s.cards}>
          <MusicBehaviour store={store} />
          <ApprovalCard store={store} scope="music" />
          <Card
            title={t('settings.downloads.policies.musicSeedingTitle', {
              defaultValue: 'Music torrent seeding and retention',
            })}
            hint={t('settings.downloads.policies.musicSeedingHint', {
              defaultValue:
                'When completed music torrents are released from your client (imported library files are never touched)',
            })}
          >
            <MusicSeedingPolicies store={store} />
          </Card>
          <Card
            title={t('settings.downloads.policies.musicUsenetTitle', {
              defaultValue: 'Music Usenet cleanup',
            })}
            hint={t('settings.downloads.policies.musicUsenetHint', {
              defaultValue: 'What happens to a completed music NZB job after import',
            })}
          >
            <MusicUsenetPolicy store={store} />
          </Card>
        </div>
      </div>

      {/* Video policies */}
      <div
        id="stg-behaviour-video"
        role="tabpanel"
        aria-label={t('settings.downloads.policies.scopeVideo', { defaultValue: 'Video' })}
        data-kind="video"
        hidden={scope !== 'video'}
      >
        <div className={s.cards}>
          <VideoBehaviour />
          <ApprovalCard store={store} scope="video" />
          <Card
            title={t('settings.downloads.policies.videoSeedingTitle', {
              defaultValue: 'Video torrent seeding and per-indexer goals',
            })}
            hint={t('settings.downloads.policies.videoSeedingHint', {
              defaultValue:
                'Global video seed goals plus tracker-specific ratio, hours, and season-pack overrides. Saves at once.',
            })}
          >
            <VideoSeedingGoals />
          </Card>
          <Card
            title={t('settings.downloads.policies.videoUsenetTitle', {
              defaultValue: 'Video Usenet cleanup',
            })}
            hint={t('settings.downloads.policies.videoUsenetHint', {
              defaultValue:
                'What happens to a completed movie or TV NZB job after import. Saves at once.',
            })}
          >
            <VideoUsenetBlocks />
          </Card>
        </div>
      </div>

      {/* Audiobooks policies */}
      <div
        id="stg-behaviour-audiobooks"
        role="tabpanel"
        aria-label={t('settings.downloads.policies.scopeAudiobooks', {
          defaultValue: 'Audiobooks',
        })}
        data-kind="audiobooks"
        hidden={scope !== 'audiobooks'}
      >
        <div className={s.cards}>
          <ApprovalCard store={store} scope="audiobooks" />
          <Card
            title={t('settings.downloads.policies.audiobookSeedingTitle', {
              defaultValue: 'Audiobook torrent seeding and retention',
            })}
            hint={t('settings.downloads.policies.audiobookSeedingHint', {
              defaultValue:
                'Dedicated seeding rules for audiobook downloads, separate from Music and Video',
            })}
          >
            <div className={s.cardPad}>
              <Note info>
                <strong>
                  {t('settings.downloads.policies.notePrivateLead', {
                    defaultValue: 'Private tracker friendly:',
                  })}
                </strong>
                {t('settings.downloads.policies.notePrivateBefore', {
                  defaultValue: ' Leaving ratio and hours at ',
                })}
                <strong>0</strong>
                {t('settings.downloads.policies.notePrivateAfter', {
                  defaultValue:
                    " keeps audiobook torrents seeding indefinitely so private trackers' ratio and hit-and-run rules are always respected.",
                })}
              </Note>
            </div>
            <AudiobookSeedingPolicies store={store} />
          </Card>
          <Card
            title={t('settings.downloads.policies.audiobookUsenetTitle', {
              defaultValue: 'Audiobook Usenet cleanup',
            })}
            hint={t('settings.downloads.policies.audiobookUsenetHint', {
              defaultValue: 'What happens to a completed audiobook NZB job after import',
            })}
          >
            <AudiobookUsenetPolicy store={store} />
          </Card>
          <Card
            title={t('settings.downloads.policies.audiobookStagingTitle', {
              defaultValue: 'Audiobook completeness and staging',
            })}
            hint={t('settings.downloads.policies.audiobookStagingHint', {
              defaultValue: 'Configured under Library > Import and files > Audiobooks',
            })}
          >
            <Row
              label={t('settings.downloads.policies.currentThresholdsLabel', {
                defaultValue: 'Current import thresholds',
              })}
              help={t('settings.downloads.policies.currentThresholdsHelp', {
                defaultValue:
                  'Import when runtime reaches {{percent}}% · Give up on short books after {{days}} days · {{wishlist}}',
                percent: abTol,
                days: abStaging,
                count: abStaging,
                wishlist: wishlistNote,
              })}
            >
              <Tag>
                {t('settings.downloads.policies.tagLibrarySetting', {
                  defaultValue: 'Library setting',
                })}
              </Tag>
              <Btn
                small
                kind="ghost"
                onClick={() => nav.go('library', 'import', { kind: 'audiobooks' })}
              >
                {t('settings.downloads.policies.btnOpenImportFiles', {
                  defaultValue: 'Open Import & files',
                })}
              </Btn>
            </Row>
          </Card>
        </div>
      </div>

      {/* Games policies */}
      <div
        id="stg-behaviour-games"
        role="tabpanel"
        aria-label={t('settings.downloads.policies.scopeGames', { defaultValue: 'Games' })}
        data-kind="games"
        hidden={scope !== 'games'}
      >
        <GamesDownloadPolicies open={scope === 'games'} />
      </div>
    </>
  );
}
