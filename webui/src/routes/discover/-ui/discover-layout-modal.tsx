import { useMemo, useState } from 'react';

import { t as i18nT, useTranslation } from '@/i18n';

import {
  DISCOVER_ZONES,
  type DiscoverLayoutSection,
  type DiscoverSectionId,
  type DiscoverZoneId,
} from '../-discover.layout';

/**
 * The Layout customizer modal: enable checkboxes plus up/down ordering per
 * zone, no drag-and-drop. The working copy is zone-grouped; saving rebuilds
 * per-zone positions from the edited order and PUTs the whole layout.
 */

const SECTION_LABELS: Record<DiscoverSectionId, string> = {
  get 'your-mixes-section'() {
    return i18nT('discover.layout.sectionYourMixes', { defaultValue: 'Your Mixes' });
  },
  get 'mood-mixes-section'() {
    return i18nT('discover.layout.sectionMoods', { defaultValue: 'Moods' });
  },
  get 'sound-mixes-section'() {
    return i18nT('discover.layout.sectionSounds', { defaultValue: 'Sounds of your library' });
  },
  get 'adv-wave'() {
    return i18nT('discover.layout.sectionAdvWave', { defaultValue: 'Adventurousness Wave' });
  },
  get 'listening-recs-section'() {
    return i18nT('discover.layout.sectionListeningRecs', {
      defaultValue: 'Listening Recommendations',
    });
  },
  get 'recommended-artists-section'() {
    return i18nT('discover.layout.sectionRecommendedArtists', {
      defaultValue: 'Recommended Artists',
    });
  },
  get 'discover-bylt-sections'() {
    return i18nT('discover.layout.sectionBylt', { defaultValue: 'Because You Listen To' });
  },
  get 'recent-releases'() {
    return i18nT('discover.layout.sectionRecentReleases', { defaultValue: 'Recent Releases' });
  },
  get 'cache-genre-releases'() {
    return i18nT('discover.layout.sectionGenreReleases', { defaultValue: 'Genre Releases' });
  },
  get 'seasonal-albums-section'() {
    return i18nT('discover.layout.sectionSeasonalAlbums', { defaultValue: 'Seasonal Albums' });
  },
  get 'cache-undiscovered'() {
    return i18nT('discover.layout.sectionUndiscovered', { defaultValue: 'Undiscovered Gems' });
  },
  get 'cache-label-explorer'() {
    return i18nT('discover.layout.sectionLabelExplorer', { defaultValue: 'Label Explorer' });
  },
  get 'your-albums-section'() {
    return i18nT('discover.layout.sectionYourAlbums', { defaultValue: 'Your Albums' });
  },
  get 'your-artists-section'() {
    return i18nT('discover.layout.sectionYourArtists', { defaultValue: 'Your Artists' });
  },
  get 'year-mixes-section'() {
    return i18nT('discover.layout.sectionYearMixes', { defaultValue: 'Year Mixes' });
  },
  get 'cache-deep-cuts'() {
    return i18nT('discover.layout.sectionDeepCuts', { defaultValue: 'Deep Cuts' });
  },
  get 'cache-genre-explorer'() {
    return i18nT('discover.layout.sectionGenreExplorer', { defaultValue: 'Genre Explorer' });
  },
  'lastfm-radio': 'Last.fm Radio',
  listenbrainz: 'ListenBrainz',
  get 'deezer-editorial'() {
    return i18nT('discover.layout.sectionDeezerEditorial', {
      defaultValue: 'Deezer Editorial',
    });
  },
  get 'sin-charts'() {
    return i18nT('discover.layout.sectionSinCharts', { defaultValue: 'SoulSync Charts' });
  },
  get 'top-charts'() {
    return i18nT('discover.layout.sectionTopCharts', { defaultValue: 'Top in your country' });
  },
  get 'music-news'() {
    return i18nT('discover.layout.sectionMusicNews', { defaultValue: 'Music news' });
  },
  get 'upcoming-concerts'() {
    return i18nT('discover.layout.sectionUpcomingConcerts', { defaultValue: 'Upcoming concerts' });
  },
  get 'further-out'() {
    return i18nT('discover.layout.sectionFurtherOut', { defaultValue: 'Further out' });
  },
  get 'build-a-playlist'() {
    return i18nT('discover.layout.sectionBuildPlaylist', { defaultValue: 'Build a Playlist' });
  },
};

export interface DiscoverLayoutModalProps {
  entries: DiscoverLayoutSection[];
  saving: boolean;
  onSave: (sections: DiscoverLayoutSection[]) => void;
  onClose: () => void;
}

export function DiscoverLayoutModal({
  entries,
  saving,
  onSave,
  onClose,
}: DiscoverLayoutModalProps) {
  const { t } = useTranslation();
  const [working, setWorking] = useState<DiscoverLayoutSection[]>(() =>
    entries.map((e) => ({ ...e })),
  );

  const byZone = useMemo(() => {
    const grouped: Record<DiscoverZoneId, DiscoverLayoutSection[]> = {
      'for-you': [],
      'new-missing': [],
      library: [],
      tools: [],
    };
    for (const entry of working) {
      if (grouped[entry.zone]) grouped[entry.zone].push(entry);
    }
    for (const zone of DISCOVER_ZONES) {
      grouped[zone.id].sort((a, b) => a.position - b.position);
    }
    return grouped;
  }, [working]);

  const toggle = (id: DiscoverSectionId) =>
    setWorking((prev) => prev.map((e) => (e.id === id ? { ...e, enabled: !e.enabled } : e)));

  const move = (id: DiscoverSectionId, delta: -1 | 1) =>
    setWorking((prev) => {
      const entry = prev.find((e) => e.id === id);
      if (!entry) return prev;
      const zoneIds = prev
        .filter((e) => e.zone === entry.zone)
        .sort((a, b) => a.position - b.position)
        .map((e) => e.id);
      const idx = zoneIds.indexOf(id);
      const swapIdx = idx + delta;
      if (idx < 0 || swapIdx < 0 || swapIdx >= zoneIds.length) return prev;
      const next = prev.map((e) => ({ ...e }));
      const a = next.find((e) => e.id === zoneIds[idx])!;
      const b = next.find((e) => e.id === zoneIds[swapIdx])!;
      const tmp = a.position;
      a.position = b.position;
      b.position = tmp;
      return next;
    });

  const handleSave = () => {
    const saved: DiscoverLayoutSection[] = [];
    for (const zone of DISCOVER_ZONES) {
      const ordered = [...byZone[zone.id]].sort((a, b) => a.position - b.position);
      ordered.forEach((entry, position) => {
        saved.push({ id: entry.id, zone: zone.id, enabled: entry.enabled, position });
      });
    }
    onSave(saved);
  };

  return (
    <div
      id="discover-layout-modal-overlay"
      className="modal-overlay"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        className="discover-layout-modal"
        role="dialog"
        aria-modal="true"
        aria-label={t('discover.layout.dialogAria', { defaultValue: 'Customize discover layout' })}
      >
        <div className="discover-layout-modal-header">
          <h2>{t('discover.layout.modalTitle', { defaultValue: 'Customize Layout' })}</h2>
          <p>
            {t('discover.layout.modalIntro', {
              defaultValue: 'Choose which sections appear on Discover and in what order.',
            })}
          </p>
          <button
            type="button"
            className="watch-all-close"
            onClick={onClose}
            aria-label={t('discover.layout.close', { defaultValue: 'Close' })}
          >
            &times;
          </button>
        </div>
        <div className="discover-layout-modal-body">
          {DISCOVER_ZONES.map((zone) => (
            <section key={zone.id} className="discover-layout-zone">
              <h3>{zone.label}</h3>
              <ul>
                {byZone[zone.id].map((entry, idx) => (
                  <li
                    key={entry.id}
                    className={'discover-layout-row' + (entry.enabled ? '' : ' is-disabled')}
                  >
                    <label className="discover-layout-check">
                      <input
                        type="checkbox"
                        checked={entry.enabled}
                        onChange={() => toggle(entry.id)}
                        aria-label={t('discover.layout.showSection', {
                          section: SECTION_LABELS[entry.id],
                          defaultValue: 'Show {{section}}',
                        })}
                      />
                      <span>{SECTION_LABELS[entry.id]}</span>
                    </label>
                    <span className="discover-layout-movers">
                      <button
                        type="button"
                        disabled={idx === 0}
                        onClick={() => move(entry.id, -1)}
                        aria-label={t('discover.layout.moveSectionUp', {
                          section: SECTION_LABELS[entry.id],
                          defaultValue: 'Move {{section}} up',
                        })}
                        title={t('discover.layout.moveUp', { defaultValue: 'Move up' })}
                      >
                        ↑
                      </button>
                      <button
                        type="button"
                        disabled={idx === byZone[zone.id].length - 1}
                        onClick={() => move(entry.id, 1)}
                        aria-label={t('discover.layout.moveSectionDown', {
                          section: SECTION_LABELS[entry.id],
                          defaultValue: 'Move {{section}} down',
                        })}
                        title={t('discover.layout.moveDown', { defaultValue: 'Move down' })}
                      >
                        ↓
                      </button>
                    </span>
                  </li>
                ))}
              </ul>
            </section>
          ))}
        </div>
        <div className="discover-layout-modal-footer">
          <button type="button" className="lib-btn" onClick={onClose} disabled={saving}>
            {t('discover.layout.cancel', { defaultValue: 'Cancel' })}
          </button>
          <button type="button" className="lib-btn primary" onClick={handleSave} disabled={saving}>
            {saving
              ? t('discover.layout.saving', { defaultValue: 'Saving…' })
              : t('discover.layout.save', { defaultValue: 'Save layout' })}
          </button>
        </div>
      </div>
    </div>
  );
}
