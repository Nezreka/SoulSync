/**
 * The Discovery tab's cards (settings-bic DESIGN.md 3.3), on the parts:
 *  - Recommendations: how adventurous, the play history they read, and the
 *    discovery pool's lookback and hemisphere (music side, their own
 *    endpoints) and how long its songs stay
 *  - Playlists: server playlist sync, the M3U files, and the three M3U path
 *    options that were on Library
 *  - Import Lists (video side): video-row-lists.tsx
 *
 * Same keys, ids and saves as the page they replace: everything here goes
 * through the store (2 s), lookback and hemisphere through store.setExtra
 * with their own endpoints. tabs/discovery/discovery-page.tsx lays them out.
 */

import { useEffect, useState, useSyncExternalStore } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { SettingsStore } from '../settings-store';

import { Card, NumberField, Row, Segmented, Select, Switch, TextField } from '../ui';
import s from '../ui/settings.module.css';
import {
  HEMISPHERES,
  HOLIDAY_MODES,
  LOOKBACK_PERIODS,
  MONTHS,
  SYNC_MODES,
  formatDay,
  parseDay,
  poolKeepChoices,
  resolveDiscovery,
  sayDay,
} from './discovery';
import { useChanged } from './downloads/behaviour-view';
import { M3uExportOptions } from './library-folders';
import { useDraft } from './parts';

export function useDiscovery(store: SettingsStore) {
  const state = useSyncExternalStore(store.subscribe, store.getState);
  return { state, values: resolveDiscovery(state.settings) };
}

async function postJson(url: string, body: unknown) {
  const response = await fetch(url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body),
  });
  return (await response.json()) as { success?: boolean };
}

/** settings.js saved these with every page save, outside /api/settings. a
 *  failed lookback was a warning beside "saved"; a failed hemisphere was
 *  only logged */
export async function saveLookback(period: unknown): Promise<boolean> {
  try {
    const result = await postJson('/api/discovery/lookback-period', { period });
    if (result.success === true) return true;
  } catch (error) {
    console.error('Error saving discovery lookback period:', error);
  }
  window.showToast?.(
    i18nT('settings.discovery.tab.saveLookbackFailed', {
      defaultValue: 'Settings saved, but discovery lookback period failed to save',
    }),
    'warning',
  );
  return true;
}

export async function saveHemisphere(hemisphere: unknown): Promise<boolean> {
  try {
    await postJson('/api/discovery/hemisphere', { hemisphere });
  } catch (error) {
    console.error('Error saving hemisphere setting:', error);
  }
  return true;
}

/**
 * The discovery pool's two settings: read from their own endpoints with
 * every settings load (not before), a pick not saved yet kept on screen.
 * null until loaded, so the hero does not read a guess back.
 */
export function usePool(store: SettingsStore) {
  const loads = useSyncExternalStore(store.subscribe, () => store.getState().loads);
  const [lookback, setLookback] = useState<string | null>(null);
  const [hemisphere, setHemisphere] = useState<string | null>(null);

  useEffect(() => {
    if (loads === 0) return;
    // a pick not saved yet (autosave off) is what the save button sends: it
    // stays on screen, as the old page's dropdown kept it until the next load
    const queued = (key: string) => {
      const value = store.queuedExtra(key);
      return typeof value === 'string' ? value : null;
    };
    void (async () => {
      const keptLookback = queued('discovery.lookback_period');
      const keptHemisphere = queued('discovery.hemisphere');
      if (keptLookback !== null) setLookback(keptLookback);
      if (keptHemisphere !== null) setHemisphere(keptHemisphere);
      if (keptLookback === null)
        try {
          const data = (await (await fetch('/api/discovery/lookback-period')).json()) as {
            period?: string;
          };
          if (store.queuedExtra('discovery.lookback_period') === undefined)
            setLookback(data.period ? String(data.period) : '30');
        } catch (error) {
          console.error('Error loading discovery lookback period:', error);
          setLookback((v) => v ?? '30');
        }
      if (keptHemisphere === null)
        try {
          const data = (await (await fetch('/api/discovery/hemisphere')).json()) as {
            hemisphere?: string;
          };
          if (store.queuedExtra('discovery.hemisphere') === undefined)
            setHemisphere(data.hemisphere || 'northern');
        } catch (error) {
          console.error('Error loading hemisphere setting:', error);
          setHemisphere((v) => v ?? 'northern');
        }
    })();
  }, [loads]); // eslint-disable-line react-hooks/exhaustive-deps

  return {
    lookback,
    hemisphere,
    pickLookback(value: string) {
      setLookback(value);
      store.setExtra('discovery.lookback_period', value, saveLookback);
    },
    pickHemisphere(value: string) {
      setHemisphere(value);
      store.setExtra('discovery.hemisphere', value, saveHemisphere);
    },
  };
}

export type Pool = ReturnType<typeof usePool>;

export function Recommendations({ store, pool }: { store: SettingsStore; pool: Pool }) {
  const { t } = useTranslation();
  const { state, values } = useDiscovery(store);
  const changed = (section: string, key: string) => useChanged(store, section, key); // eslint-disable-line react-hooks/rules-of-hooks

  const interval = useDraft(String(values.statsInterval), (raw) =>
    store.set('listening_stats', 'poll_interval', parseInt(raw, 10) || 30),
  );
  // a fresh load shows what was saved, not a half-typed number
  const loads = state.loads;
  useEffect(() => interval.reset(), [loads]); // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <>
      <Card
        title={t('settings.discovery.tab.adventurousTitle', { defaultValue: 'How adventurous' })}
        hint={t('settings.discovery.tab.adventurousHint', {
          defaultValue: 'How far recommendations stray from what you know',
        })}
      >
        <Row
          field
          label={t('settings.discovery.tab.adventurousLabel', { defaultValue: 'Adventurousness' })}
          htmlFor="discover-adventurousness"
          changed={changed('discover', 'adventurousness')}
          help={t('settings.discovery.tab.adventurousHelp', {
            defaultValue:
              'Higher pushes globally popular artists down, so more obscure picks surface. Lower keeps recommendations close to what you already know.',
          })}
          more={
            <>
              {t('settings.discovery.tab.adventurousMoreLead', { defaultValue: 'It shapes ' })}
              <strong>
                {t('settings.discovery.tab.adventurousMoreStrong', {
                  defaultValue: 'Based On Your Listening',
                })}
              </strong>
              {t('settings.discovery.tab.adventurousMoreRest', {
                defaultValue:
                  ' on the Discover page. This is the default for every profile: anyone who turns the dial on their Discover page keeps their own setting.',
              })}
            </>
          }
        >
          <span className={s.rangeLine}>
            <span className={s.rangeEnd}>
              {t('settings.discovery.tab.adventurousMin', { defaultValue: 'Safe' })}
            </span>
            <input
              type="range"
              id="discover-adventurousness"
              className={s.range}
              min="0"
              max="1"
              step="0.05"
              value={values.adventurousness}
              onChange={(event) =>
                store.set('discover', 'adventurousness', parseFloat(event.target.value))
              }
            />
            <span className={s.rangeEnd}>
              {t('settings.discovery.tab.adventurousMax', { defaultValue: 'Adventurous' })}
            </span>
            <b className={s.rangeValue} id="discover-adventurousness-val">
              {values.adventurousness.toFixed(2)}
            </b>
          </span>
        </Row>
      </Card>

      <Card
        title={t('settings.page.headings.listeningStats', { defaultValue: 'Listening stats' })}
        hint={t('settings.discovery.tab.listeningStatsHint', {
          defaultValue: 'Play history from your media server',
        })}
      >
        <Row
          label={t('settings.discovery.tab.collectStatsLabel', {
            defaultValue: 'Collect listening stats from your media server',
          })}
          htmlFor="listening-stats-enabled"
          changed={changed('listening_stats', 'enabled')}
          help={t('settings.discovery.tab.collectStatsHelp', {
            defaultValue:
              'Reads play history from your active media server (Plex, Jellyfin or Navidrome) and shows it on the Stats page.',
          })}
        >
          <Switch
            id="listening-stats-enabled"
            checked={values.statsEnabled}
            onChange={(event) => store.set('listening_stats', 'enabled', event.target.checked)}
          />
        </Row>
        <Row
          sub
          field
          off={!values.statsEnabled}
          label={t('settings.discovery.tab.pollIntervalLabel', {
            defaultValue: 'Check for new plays every',
          })}
          htmlFor="listening-stats-interval"
          changed={changed('listening_stats', 'poll_interval')}
          help={
            values.statsEnabled
              ? t('settings.discovery.tab.pollIntervalHelpOn', {
                  defaultValue: 'Between 5 minutes and a day.',
                })
              : t('settings.discovery.tab.pollIntervalHelpOff', {
                  defaultValue: 'Used once listening stats are switched on.',
                })
          }
        >
          <NumberField
            id="listening-stats-interval"
            min="5"
            max="1440"
            unit={t('settings.discovery.tab.pollIntervalUnit', { defaultValue: 'minutes' })}
            value={interval.value}
            onChange={(event) => interval.onChange(event.target.value)}
          />
        </Row>
      </Card>

      {/* the discovery pool is the music side's own */}
      <div data-music-only="" className={s.stack}>
        <Card
          title={t('settings.discovery.tab.poolTitle', { defaultValue: 'Discovery pool' })}
          hint={t('settings.discovery.tab.poolHint', {
            defaultValue: 'Where new releases for Discover come from',
          })}
        >
          <Row
            field
            label={t('settings.discovery.tab.lookbackLabel', { defaultValue: 'Lookback period' })}
            htmlFor="discovery-lookback-period"
            help={t('settings.discovery.tab.lookbackHelp', {
              defaultValue:
                'How far back to scan when an artist is added or the discovery pool refreshes. Once scanned, an artist is only checked for new releases.',
            })}
          >
            <Select
              id="discovery-lookback-period"
              value={pool.lookback ?? '30'}
              options={LOOKBACK_PERIODS.map((o) => ({ ...o }))}
              onChange={(event) => pool.pickLookback(event.target.value)}
            />
          </Row>
          <Row
            field
            label={t('settings.discovery.tab.poolKeepLabel', { defaultValue: 'Keep songs for' })}
            htmlFor="discover-pool-keep-days"
            changed={changed('discover', 'pool_keep_days')}
            help={t('settings.discovery.tab.poolKeepHelp', {
              defaultValue:
                'How long a song stays in the discovery pool after it was found. Shorter keeps the database and its backups smaller.',
            })}
            more={t('settings.discovery.tab.poolKeepMore', {
              defaultValue:
                "Older songs go the next time the pool refreshes. A shorter time leaves the Discover rows fewer songs to pick from. Your own music isn't touched.",
            })}
          >
            <Select
              id="discover-pool-keep-days"
              value={String(values.poolKeepDays)}
              options={poolKeepChoices(values.poolKeepDays)}
              onChange={(event) =>
                store.set('discover', 'pool_keep_days', parseInt(event.target.value, 10))
              }
            />
          </Row>
          <Row
            field
            label={t('settings.discovery.tab.hemisphereLabel', { defaultValue: 'Hemisphere' })}
            help={t('settings.discovery.tab.hemisphereHelp', {
              defaultValue: 'Seasonal playlists on the Discover page follow your seasons.',
            })}
            more={t('settings.discovery.tab.hemisphereMore', {
              defaultValue:
                'The southern hemisphere flips them: December is summer and June is winter. Holidays like Christmas and Halloween stay on their calendar dates.',
            })}
          >
            <Segmented
              id="discovery-hemisphere"
              label={t('settings.discovery.tab.hemisphereLabel', { defaultValue: 'Hemisphere' })}
              value={pool.hemisphere ?? 'northern'}
              options={HEMISPHERES.map((o) => ({ ...o }))}
              onChange={(value) => pool.pickHemisphere(value)}
            />
          </Row>
        </Card>
        <HolidayMusic store={store} />
      </div>
    </>
  );
}

const MONTH_OPTIONS = Array.from({ length: 12 }, (_, i) => ({
  value: String(i + 1),
  get label() {
    return MONTHS[i];
  },
}));
const DAY_OPTIONS = Array.from({ length: 31 }, (_, i) => ({
  value: String(i + 1),
  label: String(i + 1),
}));

/** one end of the season: a month and a day, saved as 'MM-DD' */
function SeasonDay({
  id,
  label,
  value,
  onChange,
  disabled,
}: {
  id: string;
  label: string;
  value: string;
  onChange: (value: string) => void;
  disabled: boolean;
}) {
  const { t } = useTranslation();
  const [month, day] = parseDay(value, value);
  return (
    <span className={s.rangeLine}>
      <Select
        id={`${id}-month`}
        aria-label={t('settings.discovery.tab.seasonMonthAria', {
          label,
          defaultValue: '{{label}} month',
        })}
        value={String(month)}
        options={MONTH_OPTIONS}
        disabled={disabled}
        onChange={(event) => onChange(formatDay(Number(event.target.value), day))}
      />
      <Select
        id={`${id}-day`}
        aria-label={t('settings.discovery.tab.seasonDayAria', {
          label,
          defaultValue: '{{label}} day',
        })}
        value={String(day)}
        options={DAY_OPTIONS}
        disabled={disabled}
        onChange={(event) => onChange(formatDay(month, Number(event.target.value)))}
      />
    </span>
  );
}

/**
 * #2332: christmas songs carry everyday genres, so they turned up in every
 * mix all year. when they may play, the season's dates, and an optional
 * Holiday genre in the files for other apps.
 */
export function HolidayMusic({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const { values } = useDiscovery(store);
  const changed = (key: string) => useChanged(store, 'holiday_music', key); // eslint-disable-line react-hooks/rules-of-hooks
  const mode = HOLIDAY_MODES.find((m) => m.value === values.holidayMode);
  const season = values.holidayMode === 'season';

  return (
    <Card
      title={t('settings.discovery.tab.holidayTitle', { defaultValue: 'Holiday music' })}
      hint={t('settings.discovery.tab.holidayHint', {
        defaultValue: "Christmas songs only when it's the season",
      })}
    >
      <Row
        field
        label={t('settings.discovery.tab.holidayModeLabel', {
          defaultValue: 'Holiday music in mixes',
        })}
        changed={changed('mode')}
        help={mode?.say ?? ''}
        more={
          <>
            {t('settings.discovery.tab.holidayMoreLead', {
              defaultValue:
                "SoulSync spots holiday music by the album's genres (Christmas, Holiday, Xmas), by titles like Jingle Bells, Silent Night, Navidad or Hanukkah, and by what you set yourself: an artist, album or track page has a ",
            })}
            <strong>
              {t('settings.discovery.tab.holidayMoreStrong', { defaultValue: 'Holiday music' })}
            </strong>
            {t('settings.discovery.tab.holidayMoreRest', {
              defaultValue:
                " switch that a rescan or a retag never undoes. The artist's genres don't count, because one Christmas record would hide all their songs. This covers daily mixes, genre mixes, discovery playlists, radio, shuffle and the player's music rows.",
            })}
          </>
        }
      >
        <Segmented
          id="holiday-music-mode"
          label={t('settings.discovery.tab.holidayModeLabel', {
            defaultValue: 'Holiday music in mixes',
          })}
          value={values.holidayMode}
          options={HOLIDAY_MODES.map((m) => ({ value: m.value, label: m.label }))}
          onChange={(value) => store.set('holiday_music', 'mode', value)}
        />
      </Row>
      <Row
        sub
        field
        off={!season}
        label={t('settings.discovery.tab.seasonStartLabel', { defaultValue: 'Season starts' })}
        changed={changed('season_start')}
        help={
          season
            ? t('settings.discovery.tab.seasonStartHelpOn', {
                day: sayDay(values.holidayStart),
                defaultValue: 'Holiday songs come back on {{day}}.',
              })
            : t('settings.discovery.tab.seasonHelpOff', {
                defaultValue: 'Used when holiday music is set to In season.',
              })
        }
      >
        <SeasonDay
          id="holiday-season-start"
          label={t('settings.discovery.tab.seasonStartLabel', { defaultValue: 'Season starts' })}
          value={values.holidayStart}
          disabled={!season}
          onChange={(value) => store.set('holiday_music', 'season_start', value)}
        />
      </Row>
      <Row
        sub
        field
        off={!season}
        label={t('settings.discovery.tab.seasonEndLabel', { defaultValue: 'Season ends' })}
        changed={changed('season_end')}
        help={
          season
            ? t('settings.discovery.tab.seasonEndHelpOn', {
                day: sayDay(values.holidayEnd),
                defaultValue: 'The last day is {{day}}. A season can run over New Year.',
              })
            : t('settings.discovery.tab.seasonHelpOff', {
                defaultValue: 'Used when holiday music is set to In season.',
              })
        }
      >
        <SeasonDay
          id="holiday-season-end"
          label={t('settings.discovery.tab.seasonEndLabel', { defaultValue: 'Season ends' })}
          value={values.holidayEnd}
          disabled={!season}
          onChange={(value) => store.set('holiday_music', 'season_end', value)}
        />
      </Row>
      <Row
        label={t('settings.discovery.tab.writeTagLabel', {
          defaultValue: 'Write a Holiday genre to your files',
        })}
        htmlFor="holiday-write-tag"
        changed={changed('write_tag')}
        help={t('settings.discovery.tab.writeTagHelp', {
          defaultValue:
            'Adds Holiday to the genre tag of holiday music, so Navidrome, AudioMuse and other apps can filter it too.',
        })}
        more={t('settings.discovery.tab.writeTagMore', {
          defaultValue:
            'Off by default. New downloads get it, and Write Tags or a retag adds it to what you have and keeps it there.',
        })}
      >
        <Switch
          id="holiday-write-tag"
          checked={values.holidayTag}
          onChange={(event) => store.set('holiday_music', 'write_tag', event.target.checked)}
        />
      </Row>
    </Card>
  );
}

export function Playlists({ store }: { store: SettingsStore }) {
  const { t } = useTranslation();
  const { values } = useDiscovery(store);
  const changed = (section: string, key: string) => useChanged(store, section, key); // eslint-disable-line react-hooks/rules-of-hooks
  const mode = SYNC_MODES.find((m) => m.value === values.syncMode);
  const replace = values.syncMode === 'replace';

  return (
    <>
      <Card
        title={t('settings.discovery.tab.syncTitle', { defaultValue: 'Server playlist sync' })}
        hint={t('settings.discovery.tab.syncHint', {
          defaultValue: 'What a sync does to the playlist on your server',
        })}
      >
        <Row
          field
          label={t('settings.discovery.tab.syncModeLabel', { defaultValue: 'Sync mode' })}
          changed={changed('playlist_sync', 'mode')}
          help={mode?.say ?? ''}
          more={t('settings.discovery.tab.syncModeMore', {
            defaultValue:
              'Replace wipes a custom image and description you set on the server. Reconcile adds new tracks and removes ones no longer in the source, so they survive. Append only ever adds.',
          })}
        >
          <Segmented
            id="playlist-sync-mode"
            label={t('settings.discovery.tab.syncModeLabel', { defaultValue: 'Sync mode' })}
            value={values.syncMode}
            options={SYNC_MODES.map((m) => ({ value: m.value, label: m.label }))}
            onChange={(value) => store.set('playlist_sync', 'mode', value)}
          />
        </Row>
        <Row
          sub
          off={!replace}
          label={t('settings.discovery.tab.backupLabel', {
            defaultValue: 'Keep a "<name> Backup" copy on the server first',
          })}
          htmlFor="create-backup"
          changed={changed('playlist_sync', 'create_backup')}
          help={
            replace
              ? t('settings.discovery.tab.backupHelpOn', {
                  defaultValue:
                    'Copies the old server playlist before Replace rebuilds it, so anything you added on the server is not lost.',
                })
              : t('settings.discovery.tab.backupHelpOff', {
                  defaultValue: 'Only Replace uses this: Reconcile and Append edit in place.',
                })
          }
          more={t('settings.discovery.tab.backupMore', {
            defaultValue:
              "SoulSync already keeps its own copy of the source playlist, so leave this off if you don't edit playlists on the server.",
          })}
        >
          <Switch
            id="create-backup"
            checked={values.createBackup}
            onChange={(event) => store.set('playlist_sync', 'create_backup', event.target.checked)}
          />
        </Row>
        <Row
          label={t('settings.discovery.tab.wishlistLabel', {
            defaultValue: 'Add missing tracks to the wishlist during sync',
          })}
          htmlFor="playlist-sync-wishlist-missing"
          changed={changed('playlist_sync', 'wishlist_missing_tracks')}
          help={t('settings.discovery.tab.wishlistHelp', {
            defaultValue:
              "Tracks a synced playlist has that your library doesn't are added to the wishlist, which queues them for download.",
          })}
          more={t('settings.discovery.tab.wishlistMore', {
            defaultValue:
              "Off: syncs skip the wishlist step and missing tracks are never added. A playlist's own organize or folder download setting still applies, and the Sync and Sync + download buttons always choose per click.",
          })}
        >
          <Switch
            id="playlist-sync-wishlist-missing"
            checked={values.wishlistMissing}
            onChange={(event) =>
              store.set('playlist_sync', 'wishlist_missing_tracks', event.target.checked)
            }
          />
        </Row>
      </Card>

      <Card
        title={t('settings.discovery.tab.m3uTitle', { defaultValue: 'M3U files' })}
        hint={t('settings.discovery.tab.m3uHint', {
          defaultValue: 'Playlist files saved beside your music',
        })}
      >
        <Row
          label={t('settings.discovery.tab.m3uAutoLabel', {
            defaultValue: 'Auto-save M3U file when downloading playlists',
          })}
          htmlFor="m3u-export-enabled"
          changed={changed('m3u_export', 'enabled')}
          help={t('settings.discovery.tab.m3uAutoHelp', {
            defaultValue:
              'Saves an M3U playlist file alongside your music. Albums are skipped: your media server already groups them.',
          })}
        >
          <Switch
            id="m3u-export-enabled"
            checked={values.m3uExport}
            onChange={(event) => store.set('m3u_export', 'enabled', event.target.checked)}
          />
        </Row>
        <Row
          label={t('settings.discovery.tab.libraryM3uLabel', {
            defaultValue: 'Keep a whole-library M3U',
          })}
          htmlFor="library-m3u-enabled"
          changed={changed('m3u_export', 'library_enabled')}
          help={t('settings.discovery.tab.libraryM3uHelp', {
            defaultValue:
              'One soulsync_library.m3u of your whole library, written again after every scan.',
          })}
          more={t('settings.discovery.tab.libraryM3uMore', {
            defaultValue:
              'Deep, incremental and full refresh scans all rewrite it, so it stays in step with the database.',
          })}
        >
          <Switch
            id="library-m3u-enabled"
            checked={values.libraryM3u}
            onChange={(event) => store.set('m3u_export', 'library_enabled', event.target.checked)}
          />
        </Row>
        <Row
          sub
          wide
          off={!values.libraryM3u}
          label={t('settings.discovery.tab.libraryM3uPathLabel', {
            defaultValue: 'Whole-library M3U folder',
          })}
          htmlFor="library-m3u-path"
          changed={changed('m3u_export', 'library_path')}
          help={
            values.libraryM3u
              ? t('settings.discovery.tab.libraryM3uPathHelpOn', {
                  defaultValue:
                    'Where the whole-library M3U is written. Empty uses the music library folder.',
                })
              : t('settings.discovery.tab.libraryM3uPathHelpOff', {
                  defaultValue: 'Used once the whole-library M3U is switched on.',
                })
          }
        >
          <TextField
            full
            mono
            id="library-m3u-path"
            icon="folder"
            placeholder={t('settings.discovery.tab.libraryM3uPathPlaceholder', {
              defaultValue: 'empty for the music library folder',
            })}
            value={values.libraryM3uPath}
            onChange={(event) => store.set('m3u_export', 'library_path', event.target.value)}
          />
        </Row>
      </Card>

      {/* the M3U path options, from Library > Folders (DESIGN 3.3) */}
      <M3uExportOptions store={store} />
    </>
  );
}
