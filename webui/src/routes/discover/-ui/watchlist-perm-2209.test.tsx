/**
 * #2209: a member whose profile has the watchlist part off gets a 403 from
 * every watchlist write, so discover shows them no watch buttons at all.
 * admins, and the moment before the permissions land, keep every button. the
 * artist map's own are in ../-map/map-page.test.tsx.
 */

import { cleanup, render } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { ADULT, clearPerms, stubPerms } from '@/test/perms';

import type { RecommendedArtist } from '../-discover.recommended';
import type { DiscoverHeroArtist } from '../-discover.types';
import type { YourArtist } from '../-discover.your-artists';
import type { ArtistPool } from '../-discover.your-artists-actions';

import { ArtistInfoModal } from './artist-info-modal';
import { DiscoverHero } from './discover-hero';
import { RecommendedModal } from './recommended-modal';
import { RecommendedShelf } from './recommended-shelf';
import { YourArtistCard } from './your-artists-shelf';

vi.mock('./backdrop-video', () => ({
  BackdropVideo: () => <div className="dsc-backdrop-video" />,
}));

afterEach(() => {
  cleanup();
  clearPerms();
});

const heroArtist: DiscoverHeroArtist = {
  artist_id: 'sp1',
  artist_name: 'Aphex Twin',
  image_url: '/img/aphex.jpg',
  genres: ['idm'],
  popularity: 84,
};

const recArtist: RecommendedArtist = {
  artist_id: 'sp1',
  artist_name: 'Aphex Twin',
  image_url: '/img/aphex.jpg',
};

const yourArtist: YourArtist = {
  id: 7,
  artist_name: 'Aphex Twin',
  image_url: '/img/aphex.jpg',
  spotify_artist_id: 'sp1',
  source_services: ['spotify'],
  active_source: 'spotify',
};

const pool: ArtistPool = {
  id: 7,
  artist_name: 'Aphex Twin',
  image_url: '/img/a.jpg',
  active_source: 'spotify',
  active_source_id: 'sp1',
  on_watchlist: 0,
  source_services: ['spotify'],
  spotify_artist_id: 'sp1',
  _related: [],
};

/** every discover surface with a watchlist write, rendered once */
function renderAll() {
  return render(
    <div>
      <DiscoverHero
        artist={heroArtist}
        count={5}
        index={0}
        watchlist={null}
        watchAllPhase="idle"
        discographyHref="/artist-detail/spotify/sp1"
        onNavigate={vi.fn()}
        onJump={vi.fn()}
        onToggleWatchlist={vi.fn()}
        onWatchAll={vi.fn()}
        onViewRecommended={vi.fn()}
        onOpenBlacklist={vi.fn()}
      />
      <RecommendedShelf
        kind="recommended"
        artists={[recArtist]}
        source="spotify"
        loaded
        watchingIds={new Set()}
        images={{}}
        buildDetailPath={(id) => `/artist-detail/spotify/${id}`}
        onAddToWatchlist={vi.fn()}
      />
      <RecommendedModal
        artists={[recArtist]}
        source="spotify"
        cachedSource={null}
        watchingIds={new Set()}
        images={{}}
        buildDetailPath={(id) => `/artist-detail/spotify/${id}`}
        onClose={vi.fn()}
        onAddToWatchlist={vi.fn()}
        onAddAll={vi.fn()}
      />
      <YourArtistCard
        artist={yourArtist}
        logos={{}}
        buildDetailPath={(id) => `/artist-detail/spotify/${id}`}
        onOpenInfo={vi.fn()}
        onToggleWatchlist={vi.fn()}
      />
      <ArtistInfoModal
        pool={pool}
        info={{}}
        phase="ready"
        logos={{}}
        buildDetailPath={(id) => `/artist/${id}`}
        onClose={vi.fn()}
        onToggleWatchlist={vi.fn()}
        onExplore={vi.fn()}
        onOpenRelated={vi.fn()}
        onViewDiscography={vi.fn()}
      />
    </div>,
  );
}

/** each watch control, by the selector that finds it */
const CONTROLS: [string, (root: HTMLElement) => Element | null][] = [
  ['hero watch toggle', (r) => r.querySelector('#discover-hero-add')],
  ['hero watch all', (r) => r.querySelector('#discover-hero-watch-all')],
  ['recommended shelf eye', (r) => r.querySelector('.ya-card-reco-btn')],
  [
    'recommended modal eye',
    (r) =>
      r.querySelector(
        '.recommended-artists-grid .recommended-card-watchlist-btn:not(.ya-card-reco-btn)',
      ),
  ],
  ['recommended modal add all', (r) => r.querySelector('#recommended-add-all-btn')],
  [
    'your artists eye',
    (r) => r.querySelector('.ya-card .ya-watchlist-btn:not(.recommended-card-watchlist-btn)'),
  ],
  [
    'info modal watch button',
    (r) =>
      [...r.querySelectorAll('#ya-info-footer button')].find((b) =>
        /watchlist/i.test(b.textContent ?? ''),
      ) ?? null,
  ],
];

describe('discover watch controls (#2209)', () => {
  it('a member with the watchlist part off sees none of them', () => {
    stubPerms({ ...ADULT, 'music.watchlist': false });
    const { container } = renderAll();
    for (const [name, find] of CONTROLS) {
      expect(find(container), name).toBeNull();
    }
    // the rest of each surface still renders
    expect(container.querySelector('#discover-hero-discography')).not.toBeNull();
  });

  it('a member with the part on keeps every one', () => {
    stubPerms({ ...ADULT, 'music.watchlist': true });
    const { container } = renderAll();
    for (const [name, find] of CONTROLS) {
      expect(find(container), name).not.toBeNull();
    }
  });

  it('an admin keeps every one even if the map says off', () => {
    stubPerms({ ...ADULT, 'music.watchlist': false }, { isAdmin: true });
    const { container } = renderAll();
    for (const [name, find] of CONTROLS) {
      expect(find(container), name).not.toBeNull();
    }
  });

  it('no map yet (no shell) keeps every one', () => {
    const { container } = renderAll();
    for (const [name, find] of CONTROLS) {
      expect(find(container), name).not.toBeNull();
    }
  });
});
