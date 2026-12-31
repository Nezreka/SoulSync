import { useTranslation } from '@/i18n';

import type { DiscographyBucket } from '../-artist-detail.types';

import { type DiscographyFilterState, liveToggleLabel } from '../-artist-detail.filters';

interface Props {
  filters: DiscographyFilterState;
  onChange: (next: DiscographyFilterState) => void;
  /** The Status group is library-only — a source artist owns nothing. */
  isSourceArtist: boolean;
  gapFillEnabled: boolean;
  onToggleGapFill: () => void;
  /** The Enhanced toggle is admin-and-library-only; absent for everyone else. */
  showViewToggle: boolean;
  enhanced: boolean;
  onToggleEnhanced: (enabled: boolean) => void;
}

const CATEGORIES: DiscographyBucket[] = ['albums', 'eps', 'singles'];

const OWNERSHIP: DiscographyFilterState['ownership'][] = ['all', 'owned', 'missing'];

/**
 * The discography filter bar, from #discography-filters in index.html and the
 * delegated handler in initializeDiscographyFilters (library.js:2174).
 *
 * Two different interaction models, and mixing them up is the obvious bug:
 *   - category and content are MULTI-toggles; each button flips independently
 *   - ownership is SINGLE-select; picking one clears its siblings
 */
export function DiscographyFilters({
  filters,
  onChange,
  isSourceArtist,
  gapFillEnabled,
  onToggleGapFill,
  showViewToggle,
  enhanced,
  onToggleEnhanced,
}: Props) {
  const { t } = useTranslation();
  const categoryLabel: Record<DiscographyBucket, string> = {
    albums: t('artist.discographyFilters.categoryAlbums', { defaultValue: 'Albums' }),
    eps: t('artist.discographyFilters.categoryEps', { defaultValue: 'EPs' }),
    singles: t('artist.discographyFilters.categorySingles', { defaultValue: 'Singles' }),
  };
  const ownershipLabel: Record<DiscographyFilterState['ownership'], string> = {
    all: t('artist.discographyFilters.ownershipAll', { defaultValue: 'All' }),
    owned: t('artist.discographyFilters.ownershipOwned', { defaultValue: 'Owned' }),
    missing: t('artist.discographyFilters.ownershipMissing', { defaultValue: 'Missing' }),
  };

  const toggleCategory = (value: DiscographyBucket) =>
    onChange({
      ...filters,
      categories: { ...filters.categories, [value]: !filters.categories[value] },
    });

  const toggleContent = (value: keyof DiscographyFilterState['content']) =>
    onChange({ ...filters, content: { ...filters.content, [value]: !filters.content[value] } });

  const selectOwnership = (value: DiscographyFilterState['ownership']) =>
    onChange({ ...filters, ownership: value });

  const cls = (active: boolean) => `discography-filter-btn${active ? ' active' : ''}`;

  return (
    <div className="discography-filters" id="discography-filters">
      {/* Enhanced replaces the discography entirely, so the filters that only
          describe the discography are hidden rather than left inert. */}
      <div className="filter-group" style={enhanced ? { display: 'none' } : undefined}>
        <span className="filter-label">
          {t('artist.discographyFilters.show', { defaultValue: 'Show' })}
        </span>
        {CATEGORIES.map((value) => (
          <button
            key={value}
            type="button"
            className={cls(filters.categories[value])}
            data-filter="category"
            data-value={value}
            onClick={() => toggleCategory(value)}
          >
            {categoryLabel[value]}
          </button>
        ))}
      </div>

      <div className="filter-divider" style={enhanced ? { display: 'none' } : undefined} />

      <div className="filter-group" style={enhanced ? { display: 'none' } : undefined}>
        <span className="filter-label">
          {t('artist.discographyFilters.include', { defaultValue: 'Include' })}
        </span>
        <button
          type="button"
          className={cls(filters.content.live)}
          data-filter="content"
          data-value="live"
          onClick={() => toggleContent('live')}
        >
          {/* Relabelled to "Non-Studio" on MusicBrainz, where the toggle governs
              the broader secondary-type set rather than just live albums. */}
          {liveToggleLabel(filters)}
        </button>
        <button
          type="button"
          className={cls(filters.content.compilations)}
          data-filter="content"
          data-value="compilations"
          onClick={() => toggleContent('compilations')}
        >
          {t('artist.discographyFilters.compilations', { defaultValue: 'Compilations' })}
        </button>
        <button
          type="button"
          className={cls(filters.content.featured)}
          data-filter="content"
          data-value="featured"
          onClick={() => toggleContent('featured')}
        >
          {t('artist.discographyFilters.featured', { defaultValue: 'Featured' })}
        </button>
      </div>

      {/* The vanilla hid this group with CSS via body[data-artist-source]; here
          it is simply not rendered. A source artist has no library, so every
          release is "missing" and the filter is meaningless. */}
      {isSourceArtist ? null : (
        <>
          <div className="filter-divider" style={enhanced ? { display: 'none' } : undefined} />
          <div className="filter-group" style={enhanced ? { display: 'none' } : undefined}>
            <span className="filter-label">
              {t('artist.discographyFilters.status', { defaultValue: 'Status' })}
            </span>
            {OWNERSHIP.map((value) => (
              <button
                key={value}
                type="button"
                className={cls(filters.ownership === value)}
                data-filter="ownership"
                data-value={value}
                onClick={() => selectOwnership(value)}
              >
                {ownershipLabel[value]}
              </button>
            ))}
          </div>
        </>
      )}

      {/* Rendered for source artists too: unlike Status, this group keeps a
          button so the vanilla's `:has(.filter-label:only-child)` rule never
          hides it, and other sources are exactly what a source artist has. */}
      <div className="filter-divider" style={enhanced ? { display: 'none' } : undefined} />
      <div className="filter-group" style={enhanced ? { display: 'none' } : undefined}>
        <span className="filter-label">
          {t('artist.discographyFilters.sources', { defaultValue: 'Sources' })}
        </span>
        <button
          type="button"
          className={cls(gapFillEnabled)}
          id="gapfill-toggle-btn"
          title={t('artist.discographyFilters.otherSourcesTitle', {
            defaultValue:
              'Also list releases your other metadata sources know about — shown in the sections below with a source badge (#1067)',
          })}
          onClick={onToggleGapFill}
        >
          {t('artist.discographyFilters.otherSources', { defaultValue: '+ Other sources' })}
        </button>
      </div>

      {showViewToggle ? (
        <>
          <div className="filter-divider" />
          <div className="filter-group">
            <span className="filter-label">
              {t('artist.discographyFilters.view', { defaultValue: 'View' })}
            </span>
            {/* "Standard" and "Enhanced" described how much UI you got, not what
                you were looking at. They are two different SOURCES: the releases
                a metadata provider says this artist put out, versus the ones
                sitting in your library. A source-only artist has no library
                record and so has no second view at all, which is the giveaway.
                data-view keeps its old values - style.css and helper.js select
                on them, and renaming them would only move the confusion. */}
            <button
              type="button"
              className={`enhanced-view-toggle-btn${enhanced ? '' : ' active'}`}
              data-view="standard"
              title={t('artist.discographyFilters.discographyViewTitle', {
                defaultValue: 'Everything this artist released, from your metadata sources',
              })}
              onClick={() => onToggleEnhanced(false)}
            >
              {t('artist.discographyFilters.viewDiscography', { defaultValue: 'Discography' })}
            </button>
            <button
              type="button"
              className={`enhanced-view-toggle-btn${enhanced ? ' active' : ''}`}
              data-view="enhanced"
              title={t('artist.discographyFilters.libraryViewTitle', {
                defaultValue: 'What you actually own, with tags, quality and bulk editing',
              })}
              onClick={() => onToggleEnhanced(true)}
            >
              {t('artist.discographyFilters.viewLibrary', { defaultValue: 'Your library' })}
            </button>
          </div>
        </>
      ) : null}
    </div>
  );
}
