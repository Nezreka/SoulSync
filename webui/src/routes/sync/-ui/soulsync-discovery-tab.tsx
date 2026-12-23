/**
 * The SoulSync Discovery tab: your personalized playlists (daily mixes, time
 * machine, hidden gems and the rest), each one ready to import.
 *
 * Their tracks already carry provider ids, so there's no identify step:
 * importing one builds it (the kind's generator), saves it as a mirror with
 * the matches inline, and lands you on it under Mirrored. Once it's in, the
 * card opens it, and the mirror's Refresh from source regenerates it (the
 * automation does too, on its schedule).
 *
 * A playlist put on the Auto-Sync board without being imported syncs to the
 * server straight from its generator, with no mirror. Its card says so, or it
 * reads as a playlist SoulSync is doing nothing with.
 */

import { useCallback, useEffect, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import type { ImportSpec } from '../-sync.importer';
import type { SsdRecord } from '../-sync.lb-tabs';

import { fetchAutomations, postMirrorPlaylist } from '../-sync.api';
import { autoSyncPersonalizedCadences } from '../-sync.autosync';
import {
  buildSsdMirrorPayload,
  fetchSsdRecords,
  postSsdRefresh,
  soulsyncSyntheticId,
} from '../-sync.lb-tabs';
import { ImportCard, ImportGrid, ImportIntro } from './import-card';
import { useImporter } from './use-importer';

const SSD_SOURCE = 'soulsync_discovery';

function recordName(record: SsdRecord): string {
  return record.name || `${record.kind} ${record.variant || ''}`.trim();
}

/** What importing one personalized playlist takes. Exported for the tests. */
export function ssdImportSpec(
  record: SsdRecord,
  onBuilt?: (record: SsdRecord, trackCount: number) => void,
): ImportSpec {
  const variant = record.variant || '';
  return {
    source: SSD_SOURCE,
    sourceId: soulsyncSyntheticId(record.kind, variant || undefined),
    name: recordName(record),
    save: async () => {
      if (!record.kind)
        throw new Error(i18nT('sync.tabs.missingKind', { defaultValue: 'Missing kind' }));
      const data = await postSsdRefresh(record.kind, variant);
      if (!data.success)
        throw new Error(
          data.error || i18nT('sync.tabs.generatorFailed', { defaultValue: 'Generator failed' }),
        );
      const built = (data.playlist ?? {}) as SsdRecord;
      const tracks = data.tracks ?? [];
      const name = built.name || recordName(record);
      if (tracks.length === 0) {
        throw new Error(
          i18nT('sync.tabs.ssdGeneratedZeroTracks', {
            defaultValue:
              "'{{name}}' generated 0 tracks. Try widening the playlist's config in Discover.",
            name,
          }),
        );
      }
      const res = await postMirrorPlaylist(
        buildSsdMirrorPayload(record.kind, variant, name, tracks),
      );
      if (!res.success || typeof res.playlist_id !== 'number') {
        throw new Error(
          res.error ||
            i18nT('sync.tabs.couldntImport', {
              defaultValue: "Couldn't import {{name}}",
              name,
            }),
        );
      }
      onBuilt?.({ ...record, ...built }, tracks.length);
      return res.playlist_id;
    },
  };
}

/** runs of records sharing a group, in order */
function ssdSections(
  records: SsdRecord[],
): { key: string; group?: string; records: SsdRecord[] }[] {
  const sections: { key: string; group?: string; records: SsdRecord[] }[] = [];
  for (const record of records) {
    const last = sections[sections.length - 1];
    if (last && last.group === record.group) last.records.push(record);
    else {
      sections.push({
        key: `section-${sections.length}-${record.group ?? ''}`,
        group: record.group,
        records: [record],
      });
    }
  }
  return sections;
}

export function SoulsyncDiscoveryTab() {
  const { t } = useTranslation();
  const [records, setRecords] = useState<SsdRecord[] | null>(null);
  const [placeholder, setPlaceholder] = useState<
    | { kind: 'loading' }
    | { kind: 'serverError'; error: string }
    | { kind: 'error'; message: string }
  >({ kind: 'loading' });
  const [refreshing, setRefreshing] = useState(false);
  const [cadences, setCadences] = useState<Map<string, string>>(new Map());
  const importer = useImporter();

  // what Auto-Sync already keeps up, read beside the list. the list never
  // waits on it and a failure only means the cards say less
  const loadCadences = useCallback(async () => {
    try {
      const response = await fetchAutomations();
      const data: unknown = await response.json();
      const rows = Array.isArray(data)
        ? data
        : ((data as { automations?: unknown[] } | null)?.automations ?? []);
      setCadences(autoSyncPersonalizedCadences(rows as never[]));
    } catch {
      setCadences(new Map());
    }
  }, []);

  const load = useCallback(async () => {
    void loadCadences();
    setPlaceholder({ kind: 'loading' });
    setRecords(null);
    setRefreshing(true);
    try {
      const { records: rows, error } = await fetchSsdRecords();
      if (error) {
        setPlaceholder({ kind: 'serverError', error });
        return;
      }
      setRecords(rows);
    } catch (err) {
      const message =
        err instanceof Error
          ? err.message
          : t('sync.tabs.unknownError', { defaultValue: 'unknown error' });
      setPlaceholder({ kind: 'error', message });
      window.showToast?.(
        t('sync.tabs.errorLoadingSsd', {
          defaultValue: 'Error loading SoulSync Discovery: {{message}}',
          message,
        }),
        'error',
      );
    } finally {
      setRefreshing(false);
    }
  }, [loadCadences, t]);

  useEffect(() => {
    void load();
  }, [load]);

  /** a built playlist's card shows its real count without a reload */
  const onBuilt = useCallback((built: SsdRecord, trackCount: number) => {
    setRecords((current) =>
      (current ?? []).map((row) =>
        row.kind === built.kind && (row.variant || '') === (built.variant || '')
          ? { ...row, ...built, track_count: trackCount, is_stale: false, _never_generated: false }
          : row,
      ),
    );
  }, []);

  const remaining = (records ?? []).filter(
    (r) =>
      importer.statusOf(SSD_SOURCE, soulsyncSyntheticId(r.kind, r.variant || undefined)) === 'new',
  );
  const placeholderText =
    placeholder.kind === 'loading'
      ? t('sync.tabs.loadingSsd', {
          defaultValue: '🔄 Loading SoulSync Discovery playlists...',
        })
      : placeholder.kind === 'serverError'
        ? t('sync.tabs.errorWithIcon', { defaultValue: '❌ {{error}}', error: placeholder.error })
        : t('sync.tabs.errorWithMessage', {
            defaultValue: '❌ Error: {{message}}',
            message: placeholder.message,
          });

  return (
    <div>
      <div className="playlist-header">
        <h3>
          {t('sync.tabs.soulsyncDiscoveryPlaylists', {
            defaultValue: 'SoulSync Discovery Playlists',
          })}
        </h3>
        <button
          type="button"
          className="refresh-button soulsync-discovery"
          id="soulsync-discovery-sync-refresh-btn"
          disabled={refreshing}
          onClick={() => void load()}
        >
          {refreshing
            ? t('sync.tabs.loading', { defaultValue: '🔄 Loading...' })
            : t('sync.tabs.refresh', { defaultValue: '🔄 Refresh' })}
        </button>
      </div>
      <div className="playlist-scroll-container">
        {records === null || records.length === 0 ? (
          <div className="playlist-placeholder">
            {records === null
              ? placeholderText
              : t('sync.tabs.noSsdPlaylists', {
                  defaultValue:
                    'No SoulSync Discovery playlists yet. Open the Discover page and generate a few personalized playlists first.',
                })}
          </div>
        ) : (
          <>
            <ImportIntro
              remaining={remaining.length}
              onImportAll={() =>
                void importer.importAll(remaining.map((r) => ssdImportSpec(r, onBuilt)))
              }
            />
            {/* a heading wherever the section changes: 41 cards in one run read
                as a pile. each section is its own grid under its heading */}
            {ssdSections(records).map((section) => (
              <div key={section.key}>
                {section.group ? <div className="ssd-group-title">{section.group}</div> : null}
                <ImportGrid>
                  {section.records.map((r) => {
                    const rid = soulsyncSyntheticId(r.kind, r.variant || undefined);
                    const count = r.track_count || 0;
                    const what = r.description || r.kind;
                    const cadence = cadences.get(rid);
                    const meta = r._never_generated
                      ? t('sync.tabs.ssdNotBuiltMeta', {
                          defaultValue: 'Not built yet · {{what}}',
                          what,
                        })
                      : t('sync.tabs.ssdTrackMeta', {
                          count,
                          defaultValue_one: '{{count}} track · {{what}}',
                          defaultValue_other: '{{count}} tracks · {{what}}',
                          what,
                        });
                    return (
                      <ImportCard
                        key={rid}
                        id={`soulsync-discovery-sync-card-${rid}`}
                        name={recordName(r)}
                        meta={meta}
                        glyph="✨"
                        status={importer.statusOf(SSD_SOURCE, rid)}
                        note={
                          cadence !== undefined
                            ? t('sync.tabs.autoSyncCadence', {
                                defaultValue: 'Auto-Sync, {{cadence}}',
                                cadence,
                              })
                            : undefined
                        }
                        onAction={() => void importer.importOrOpen(ssdImportSpec(r, onBuilt))}
                        onEdit={importer.editorFor(SSD_SOURCE, rid, recordName(r))}
                      />
                    );
                  })}
                </ImportGrid>
              </div>
            ))}
          </>
        )}
      </div>
    </div>
  );
}
