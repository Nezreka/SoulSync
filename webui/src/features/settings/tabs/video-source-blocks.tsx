/**
 * The video side's groups in the torrent and usenet sheets ("For video"):
 * the seeding goals with their per-indexer overrides, and what happens to a
 * usenet job once imported. (Grabbing the next release when one fails moved
 * to Downloads > Behaviour, Video.) Were video-settings.js; they are
 * keys of the video downloads config (video-downloads.ts), saved whole when a
 * field is left or a box ticked or a mode picked. The page saved the four
 * seeding goals only when another of these fields saved (nothing listened to
 * them), so an edit to one alone could be lost: each saves now.
 */

import { useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import {
  ActionRow,
  Btn,
  FieldNote,
  Item,
  Items,
  NumberField,
  Row,
  Select,
  Switch,
  itemClass,
} from '../ui';
import { useCommit } from './commit';
import { useVideoDownloads, videoDownloads } from './video-downloads';

/** the seeding goals' help, said once for music and once for video */
function SeedMore() {
  const { t } = useTranslation();
  return (
    <>
      {t('settings.common.videoSourceBlocks.seedMoreNoRemove', {
        defaultValue: 'Both at 0 means a torrent is never removed.',
      })}{' '}
      <strong>SoulSync</strong>
      {t('settings.common.videoSourceBlocks.seedMoreSoulsync', {
        defaultValue:
          ': SoulSync watches the client and removes the torrent when a goal is met (your imported library copy is separate and never touched).',
      })}{' '}
      <strong>
        {t('settings.common.videoSourceBlocks.seedMoreTorrentClient', {
          defaultValue: 'Torrent client',
        })}
      </strong>
      {t('settings.common.videoSourceBlocks.seedMoreClient', {
        defaultValue:
          ": SoulSync writes the ratio and time limit into the client, which enforces them itself. It shows in the client's share-limit dialog and works even when SoulSync is off.",
      })}
    </>
  );
}

export const SEED_MORE = <SeedMore />;

export const SEED_MODES = [
  {
    value: 'soulsync',
    get label() {
      return i18nT('settings.common.videoSourceBlocks.seedModeSoulsync', {
        defaultValue: 'SoulSync (watches the client and removes)',
      });
    },
  },
  {
    value: 'client',
    get label() {
      return i18nT('settings.common.videoSourceBlocks.seedModeClient', {
        defaultValue: 'Torrent client (writes its own seed limit)',
      });
    },
  },
];

/** what happens to a usenet job once imported: music and video say the same */
export const USENET_REMOVE = [
  {
    value: 'off',
    get label() {
      return i18nT('settings.common.videoSourceBlocks.usenetLeave', {
        defaultValue: 'Leave it in the client',
      });
    },
  },
  {
    value: 'history',
    get label() {
      return i18nT('settings.common.videoSourceBlocks.usenetHistory', {
        defaultValue: "Remove it from the client's history",
      });
    },
  },
  {
    value: 'files',
    get label() {
      return i18nT('settings.common.videoSourceBlocks.usenetFiles', {
        defaultValue: "Remove it and delete what's left in its folder",
      });
    },
  },
];

type Rules = Record<string, Record<string, number>>;
interface Indexer {
  id: number;
  name: string;
  privacy?: string;
  protocol?: string;
}

const str = (v: unknown) => (typeof v === 'string' ? v : typeof v === 'number' ? String(v) : '');

export function VideoSeedingGoals() {
  const { t } = useTranslation();
  const { config, loads } = useVideoDownloads();
  // shown on the Sources tab of both sides: the config it edits loads with
  // it (once a page), not only with the Library tab or the video side
  useEffect(() => void videoDownloads.load(), []);
  const [indexers, setIndexers] = useState<Indexer[] | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const rules = (config?.seed_overrides || {}) as Rules;
  // one hook each: a hook's ref follows one element
  const saveRatio = useCommit<HTMLInputElement>(() => void videoDownloads.save());
  const saveHours = useCommit<HTMLInputElement>(() => void videoDownloads.save());
  const saveRules = useCommit<HTMLDivElement>(() => void videoDownloads.save());

  /** settings.js loadSeedIndexers: Prowlarr's torrent indexers */
  async function loadIndexers() {
    setNote(t('settings.common.videoSourceBlocks.noteLoading', { defaultValue: 'Loading…' }));
    try {
      const r = await fetch('/api/prowlarr/indexers', { headers: { Accept: 'application/json' } });
      const d = r.ok ? ((await r.json()) as { success?: boolean; indexers?: Indexer[] }) : null;
      if (!d || !d.success) {
        setNote(
          t('settings.common.videoSourceBlocks.noteProwlarrNotSetUp', {
            defaultValue: "Prowlarr isn't set up yet (Downloads, Sources, Indexers).",
          }),
        );
        return;
      }
      // usenet has no seeding, so no rules that can never fire
      setIndexers((d.indexers || []).filter((i) => i.protocol !== 'usenet'));
      setNote(null);
    } catch {
      setNote(
        t('settings.common.videoSourceBlocks.noteProwlarrUnreachable', {
          defaultValue: "Couldn't reach Prowlarr.",
        }),
      );
    }
  }

  /** a rule typed: blank inherits the goal, 0 exempts the tracker */
  function setRule(id: number, field: string, raw: string) {
    const all: Rules = { ...rules };
    const rule = { ...all[String(id)] };
    const v = raw.trim();
    if (v === '') delete rule[field];
    else rule[field] = field === 'ratio' ? parseFloat(v) : parseInt(v, 10);
    if (Object.keys(rule).length) all[String(id)] = rule;
    else delete all[String(id)];
    videoDownloads.edit({ seed_overrides: all });
  }

  const num = (idx: Indexer, field: string, ph: string, step: string, name: string) => {
    const r = rules[String(idx.id)] || {};
    const v = r[field];
    return (
      <NumberField
        min="0"
        step={step}
        placeholder={ph}
        aria-label={t('settings.common.videoSourceBlocks.numAria', {
          defaultValue: '{{name}} for {{indexer}}',
          name,
          indexer: idx.name,
        })}
        data-vseed-idx={idx.id}
        data-vseed-field={field}
        key={`${field}-${loads}`}
        defaultValue={v === undefined || v === null ? '' : v}
        onInput={(event) => setRule(idx.id, field, (event.target as HTMLInputElement).value)}
      />
    );
  };

  return (
    <div id="video-seeding-goals">
      <Row
        field
        label={t('settings.common.videoSourceBlocks.seedRatioLabel', {
          defaultValue: 'Seed until a ratio of',
        })}
        htmlFor="video-seed-ratio"
        help={t('settings.common.videoSourceBlocks.seedRatioHelp', {
          defaultValue:
            'Remove a finished torrent once it reaches this ratio or the hours below, whichever comes first.',
        })}
        more={SEED_MORE}
      >
        <NumberField
          id="video-seed-ratio"
          min="0"
          step="0.1"
          placeholder="0"
          ref={saveRatio}
          value={config ? str(config.seed_ratio_goal ?? 0) : ''}
          onChange={(event) => videoDownloads.edit({ seed_ratio_goal: event.target.value })}
        />
      </Row>
      <Row
        field
        sub
        label={t('settings.common.videoSourceBlocks.seedHoursLabel', {
          defaultValue: 'Or hours seeded',
        })}
        htmlFor="video-seed-hours"
      >
        <NumberField
          id="video-seed-hours"
          unit={t('settings.common.videoSourceBlocks.unitHours', { defaultValue: 'hours' })}
          min="0"
          step="1"
          placeholder="0"
          ref={saveHours}
          value={config ? str(config.seed_time_goal_hours ?? 0) : ''}
          onChange={(event) => videoDownloads.edit({ seed_time_goal_hours: event.target.value })}
        />
      </Row>
      <Row
        sub
        label={t('settings.common.videoSourceBlocks.deleteClientCopyLabel', {
          defaultValue: "Also delete the client's copy",
        })}
        htmlFor="video-seed-remove-data"
      >
        <Switch
          id="video-seed-remove-data"
          checked={config ? config.seed_remove_data !== false : true}
          onChange={(event) =>
            void videoDownloads.change({ seed_remove_data: event.target.checked })
          }
        />
      </Row>
      <Row
        field
        sub
        label={t('settings.common.videoSourceBlocks.enforcedByLabel', {
          defaultValue: 'Enforced by',
        })}
        htmlFor="video-seed-mode"
      >
        <Select
          id="video-seed-mode"
          value={config ? str(config.seed_mode) || 'soulsync' : 'soulsync'}
          onChange={(event) => void videoDownloads.change({ seed_mode: event.target.value })}
          options={SEED_MODES}
        />
      </Row>
      <div id="video-seed-per-indexer">
        <ActionRow
          label={t('settings.common.videoSourceBlocks.perIndexerLabel', {
            defaultValue: 'Per-indexer goals',
          })}
          help={t('settings.common.videoSourceBlocks.perIndexerHelp', {
            defaultValue:
              'A private tracker wants a ratio or a week of seeding, a public one wants nothing. Leave a box blank to use the goal above; type 0 to exempt that tracker.',
          })}
        >
          <Btn small id="video-seed-idx-refresh" onClick={() => void loadIndexers()}>
            {t('settings.common.videoSourceBlocks.loadIndexersButton', {
              defaultValue: 'Load indexers',
            })}
          </Btn>
        </ActionRow>
        <FieldNote>
          {t('settings.common.videoSourceBlocks.indexersNoteLead', {
            defaultValue: 'Sonarr and Radarr put seed rules on the indexer, not globally.',
          })}{' '}
          <strong>
            {t('settings.common.videoSourceBlocks.indexersNotePackHours', {
              defaultValue: 'Pack hours',
            })}
          </strong>{' '}
          {t('settings.common.videoSourceBlocks.indexersNoteRest', {
            defaultValue: 'is the longer window season packs get (blank means the same as Hours).',
          })}
        </FieldNote>
        <Items id="video-seed-idx-rows" ref={saveRules}>
          {note !== null ? (
            <FieldNote>{note}</FieldNote>
          ) : indexers === null ? (
            <FieldNote>
              {t('settings.common.videoSourceBlocks.loadIndexersNote', {
                defaultValue: 'Load indexers to list the torrent indexers from Prowlarr.',
              })}
            </FieldNote>
          ) : !indexers.length ? (
            <FieldNote>
              {t('settings.common.videoSourceBlocks.noIndexersNote', {
                defaultValue:
                  'No torrent indexers in Prowlarr. Usenet never seeds, so only torrent indexers show here.',
              })}
            </FieldNote>
          ) : (
            indexers.map((idx) => (
              <Item key={idx.id} data-indexer="">
                <span className={itemClass.dim}>#{idx.id}</span>
                <span className={itemClass.main}>{idx.name}</span>
                {idx.privacy ? <span className={itemClass.dim}>{idx.privacy}</span> : null}
                <span className={itemClass.cells}>
                  <span className={itemClass.dim}>
                    {t('settings.common.videoSourceBlocks.fieldRatio', { defaultValue: 'Ratio' })}
                  </span>
                  {num(
                    idx,
                    'ratio',
                    t('settings.common.videoSourceBlocks.placeholderInherit', {
                      defaultValue: 'inherit',
                    }),
                    '0.1',
                    t('settings.common.videoSourceBlocks.fieldRatio', { defaultValue: 'Ratio' }),
                  )}
                  <span className={itemClass.dim}>
                    {t('settings.common.videoSourceBlocks.fieldHours', { defaultValue: 'Hours' })}
                  </span>
                  {num(
                    idx,
                    'hours',
                    t('settings.common.videoSourceBlocks.placeholderInherit', {
                      defaultValue: 'inherit',
                    }),
                    '1',
                    t('settings.common.videoSourceBlocks.fieldHours', { defaultValue: 'Hours' }),
                  )}
                  <span className={itemClass.dim}>
                    {t('settings.common.videoSourceBlocks.fieldPackHours', {
                      defaultValue: 'Pack hours',
                    })}
                  </span>
                  {num(
                    idx,
                    'pack_hours',
                    t('settings.common.videoSourceBlocks.placeholderSame', {
                      defaultValue: 'same',
                    }),
                    '1',
                    t('settings.common.videoSourceBlocks.fieldPackHours', {
                      defaultValue: 'Pack hours',
                    }),
                  )}
                </span>
              </Item>
            ))
          )}
        </Items>
      </div>
    </div>
  );
}

export function VideoUsenetBlocks() {
  const { t } = useTranslation();
  const { config } = useVideoDownloads();
  useEffect(() => void videoDownloads.load(), []);
  return (
    <Row
      stack
      id="video-usenet-remove-completed-group"
      label={t('settings.common.videoSourceBlocks.usenetWhenImportedLabel', {
        defaultValue: 'When a download has imported',
      })}
      htmlFor="video-usenet-remove-completed"
      help={t('settings.common.videoSourceBlocks.usenetWhenImportedHelp', {
        defaultValue:
          'SoulSync already clears the file it imported; this also takes the job out of the client and, with the last option, deletes what it left behind (nfo, sample). Failed and import-failed downloads keep their job for Manual import, and a season pack only goes when every episode in it imported.',
      })}
    >
      <Select
        id="video-usenet-remove-completed"
        value={config ? str(config.usenet_remove_completed) || 'off' : 'off'}
        onChange={(event) =>
          void videoDownloads.change({ usenet_remove_completed: event.target.value })
        }
        options={USENET_REMOVE}
      />
    </Row>
  );
}
