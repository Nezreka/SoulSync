import { createMemoryHistory } from '@tanstack/react-router';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { AppRouterProvider, createAppRouter } from '@/app/router';
import { SHELL_LIBRARY_SCOPE_CHANGED_EVENT } from '@/platform/shell/bridge';
import { server } from '@/test/msw';
import { createTestQueryClient } from '@/test/query-client';
import { createShellBridge } from '@/test/shell-bridge';

import { SEARCH_DEBOUNCE_MS } from './-search.helpers';
import { resetPersistedSearch } from './-search.use-controller';

function renderRoute(path: string) {
  const queryClient = createTestQueryClient();
  const history = createMemoryHistory({ initialEntries: [path] });
  const router = createAppRouter({ history, queryClient });
  return { router, ...render(<AppRouterProvider router={router} queryClient={queryClient} />) };
}

/**
 * Wait for the page to be on screen.
 *
 * The subtitle rather than the word "Search": the page title and the basic
 * panel's submit button both read "Search", so matching on it is ambiguous.
 */
const settled = () =>
  screen.findByText('Find any artist, album or track, then download it tagged and filed');

beforeEach(() => {
  resetPersistedSearch();
  // Without a bridge the route's beforeLoad cannot ask whether the page is
  // allowed, and redirects to the profile home before rendering anything.
  window.SoulSyncWebShellBridge = createShellBridge();
  server.use(
    http.get('/status', () => HttpResponse.json({ metadata_source: { source: 'spotify' } })),
    // soulseek included on purpose: it needs an slskd URL like any other
    // credentialed source, so leaving it out makes the picker (correctly) send
    // its clicks to Settings instead of switching to basic mode.
    // Basic search asks for its chip row on mount.
    http.get('/api/search/sources', () =>
      HttpResponse.json({
        mode: 'soulseek',
        sources: [{ name: 'soulseek', display_name: 'Soulseek' }],
      }),
    ),
    http.post('/api/search', () => HttpResponse.json({ results: [] })),
    http.get('/api/settings/config-status', () =>
      HttpResponse.json({
        spotify: { configured: true },
        deezer: { configured: true },
        soulseek: { configured: true },
      }),
    ),
  );
});

afterEach(() => {
  cleanup();
  document.querySelectorAll('#search-page').forEach((node) => node.remove());
  delete window._searchPageSetQuery;
});

describe('the search route', () => {
  it('renders without the shell’s .page class', async () => {
    // `.page { display: none }` and the shell only adds `.active` for legacy
    // pages, so a React page wearing it renders invisibly — with every test
    // still passing. This is the label-detail trap.
    await renderRoute('/search');
    await settled();

    const host = document.getElementById('webui-react-root') ?? document.body;
    expect(host.querySelector('.page')).toBeNull();
  });

  it('shows the header and an idle page with no dropdown', async () => {
    await renderRoute('/search');
    await settled();

    expect(document.getElementById('enhanced-dropdown')?.className).toContain('hidden');
    expect(document.getElementById('enhanced-search-input')).not.toBeNull();
  });

  it('shows explore and browse categories when search is idle', async () => {
    await renderRoute('/search');
    await settled();

    const explore = document.getElementById('enh-explore-section');
    expect(explore).not.toBeNull();
    expect(screen.getByRole('heading', { name: 'Browse' })).toBeInTheDocument();
    expect(screen.getByText('Top trending')).toBeInTheDocument();
  });

  it('a browse tile opens its browse view right here, not a search for its name (#1935)', async () => {
    server.use(
      http.get('/api/discover/genre-deep-dive', ({ request }) =>
        HttpResponse.json({
          success: true,
          genre: new URL(request.url).searchParams.get('genre'),
          artists: [{ name: 'Kavinsky', entity_id: 'a1', source: 'deezer' }],
          albums: [{ name: 'OutRun', artist_name: 'Kavinsky', entity_id: 'al1', source: 'deezer' }],
          tracks: [
            { name: 'Nightcall', artist_name: 'Kavinsky', entity_id: 't1', source: 'deezer' },
          ],
          related_genres: [{ genre: 'Synthwave', count: 3 }],
        }),
      ),
    );
    const { router } = await renderRoute('/search');
    await settled();

    act(() => screen.getByText('Electronic & dance').click());

    await waitFor(() =>
      expect(router.state.location.search).toMatchObject({ browse: 'genre:electronic' }),
    );
    expect(await screen.findByRole('heading', { name: 'Electronic' })).toBeInTheDocument();
    expect((await screen.findAllByText('Nightcall')).length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: 'Synthwave' })).toBeInTheDocument();
    expect((document.getElementById('enhanced-search-input') as HTMLInputElement).value).toBe('');
    expect(document.getElementById('enh-explore-section')).toBeNull();
  });

  it("#1984: a genre tile shows what's charting on Deezer when Deezer answers", async () => {
    const asked: string[] = [];
    server.use(
      http.get('/api/search/browse/deezer', ({ request }) => {
        asked.push(new URL(request.url).searchParams.get('tile') ?? '');
        return HttpResponse.json({
          success: true,
          available: true,
          tracks: [{ name: 'Apple', artist_name: 'Charli xcx', entity_id: '1', source: 'deezer' }],
          albums: [
            { name: 'GET MEAN', artist_name: 'Boy Harsher', entity_id: '5', source: 'deezer' },
          ],
          artists: [],
        });
      }),
    );
    await renderRoute('/search?browse=genre%3Aelectronic');
    expect((await screen.findAllByText('Apple')).length).toBeGreaterThan(0);
    expect(screen.getByRole('heading', { name: 'Electronic & dance' })).toBeInTheDocument();
    expect(screen.getByText('Charting on Deezer right now in this genre')).toBeInTheDocument();
    expect(asked).toEqual(['genre:electronic']);
  });

  it('a browse url opens straight onto its view, and typing takes over', async () => {
    server.use(
      http.get('/api/discover/recent-releases', () =>
        HttpResponse.json({
          success: true,
          source: 'deezer',
          albums: [{ album_name: 'Fresh One', artist_name: 'New Artist', album_deezer_id: '9' }],
        }),
      ),
    );
    await renderRoute('/search?browse=new');
    expect((await screen.findAllByText('Fresh One')).length).toBeGreaterThan(0);
    expect(screen.getByRole('heading', { name: 'New releases' })).toBeInTheDocument();
  });

  it('renders #enhanced-main-results-area, where download bubbles land', async () => {
    // showSearchDownloadBubbles renders into this id and silently returns
    // without it, so every download started from search would draw nowhere.
    await renderRoute('/search');
    await settled();
    expect(document.getElementById('enhanced-main-results-area')).not.toBeNull();
  });

  it('renders the basic-search panel itself', async () => {
    // It used to be the vanilla #basic-search-section, MOVED into the React
    // tree by an adoption hook. React owns it now, so the panel and its
    // controls must exist without any legacy markup in the document.
    const { container } = renderRoute('/search');
    await settled();

    const section = container.querySelector('#basic-search-section') as HTMLElement;
    expect(section).not.toBeNull();
    expect(section.querySelector('#downloads-search-input')).not.toBeNull();
    expect(section.querySelector('#downloads-search-btn')).not.toBeNull();
    expect(section.querySelector('#bs-source-row')).not.toBeNull();
    expect(section.querySelector('#search-results-area')).not.toBeNull();
    // Asserted against `container`, not document.body: the question is whether
    // REACT rendered it, and a body-scoped query answers yes to anything.
  });

  it('shows the basic panel only when Soulseek is the active source', async () => {
    // `.search-section` is display:none until `.active`, so this class IS
    // whether basic search is on screen at all.
    renderRoute('/search');
    await settled();

    const section = document.getElementById('basic-search-section') as HTMLElement;
    const enhanced = document.getElementById('enhanced-search-section') as HTMLElement;
    expect(section.classList.contains('active')).toBe(false);
    expect(enhanced.classList.contains('active')).toBe(true);

    const icon = document.querySelector('#enh-source-row [data-source="soulseek"]');
    act(() => (icon as HTMLButtonElement).click());

    await waitFor(() => expect(section.classList.contains('active')).toBe(true));
    // And exactly one of the two is showing.
    expect(enhanced.classList.contains('active')).toBe(false);
  });

  it('takes the whole panel with it on unmount', async () => {
    // The adoption hook had to put the borrowed node back or basic search
    // stayed broken until a reload. Owning the markup removes that hazard —
    // this pins that nothing is left behind in the document.
    const { unmount } = renderRoute('/search');
    await settled();
    expect(document.getElementById('basic-search-section')).not.toBeNull();

    unmount();
    expect(document.getElementById('basic-search-section')).toBeNull();
  });

  it('exposes _searchPageSetQuery for the global widget handoff', async () => {
    const { unmount } = renderRoute('/search');
    await settled();
    expect(typeof window._searchPageSetQuery).toBe('function');

    unmount();
    // Cleaned up, so a stale page cannot answer for a live one.
    await waitFor(() => expect(window._searchPageSetQuery).toBeUndefined());
  });
});

describe('the sidebar opens a fresh search (#1937)', () => {
  const input = () => document.getElementById('enhanced-search-input') as HTMLInputElement;
  function type(value: string) {
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set as (
      v: string,
    ) => void;
    act(() => {
      setter.call(input(), value);
      input().dispatchEvent(new Event('input', { bubbles: true }));
    });
  }

  afterEach(() => {
    window.__soulsyncFreshNav = null;
  });

  it('coming back without the sidebar keeps the last search', async () => {
    const first = renderRoute('/search');
    await settled();
    type('radiohead');
    // the controller takes the query after the debounce
    await act(() => new Promise((resolve) => setTimeout(resolve, SEARCH_DEBOUNCE_MS + 50)));
    first.unmount();

    renderRoute('/search');
    await settled();
    expect(input().value).toBe('radiohead');
  });

  it('a sidebar click starts empty', async () => {
    const first = renderRoute('/search');
    await settled();
    type('radiohead');
    // the controller takes the query after the debounce
    await act(() => new Promise((resolve) => setTimeout(resolve, SEARCH_DEBOUNCE_MS + 50)));
    first.unmount();

    window.__soulsyncFreshNav = 'search';
    renderRoute('/search');
    await settled();
    expect(input().value).toBe('');
    expect(window.__soulsyncFreshNav).toBeNull();
  });

  it('a sidebar click while already here clears it', async () => {
    renderRoute('/search');
    await settled();
    type('radiohead');

    act(() => {
      window.dispatchEvent(new CustomEvent('soulsync:fresh-nav', { detail: { pageId: 'search' } }));
    });
    await waitFor(() => expect(input().value).toBe(''));
  });

  it('another page in the sidebar leaves it alone', async () => {
    renderRoute('/search');
    await settled();
    type('radiohead');

    act(() => {
      window.dispatchEvent(
        new CustomEvent('soulsync:fresh-nav', { detail: { pageId: 'library' } }),
      );
    });
    expect(input().value).toBe('radiohead');
  });
});

describe('the download bubbles handoff', () => {
  it('asks vanilla to repaint the bubbles on mount', async () => {
    // The bubble store and painter are vanilla; this page recreates the
    // #enhanced-main-results-area container with a static placeholder on
    // every mount, so without this call in-flight downloads vanish after
    // navigating away and back.
    const repaint = vi.fn();
    window.showSearchDownloadBubbles = repaint;
    renderRoute('/search');
    await waitFor(() => expect(repaint).toHaveBeenCalled());
    delete window.showSearchDownloadBubbles;
  });
});

describe('the dropdown state machine', () => {
  /** Type into the real input the way a keystroke does. */
  function type(value: string) {
    const input = document.getElementById('enhanced-search-input') as HTMLInputElement;
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set as (
      v: string,
    ) => void;
    act(() => {
      setter.call(input, value);
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
  }

  it('stays shut for a query shorter than two characters', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      renderRoute('/search');
      await settled();

      type('a');
      act(() => vi.advanceTimersByTime(SEARCH_DEBOUNCE_MS + 50));
      expect(document.getElementById('enhanced-dropdown')?.className).toContain('hidden');
    } finally {
      vi.useRealTimers();
    }
  });

  /**
   * Which body is SHOWING.
   *
   * All three are always in the DOM and only the `hidden` class differs, so
   * asserting on text alone proves nothing — "No results found" is present even
   * while results are on screen.
   */
  function visibleBody(): string {
    const shown = (id: string) => {
      const el = document.getElementById(id);
      return el !== null && !el.className.includes('hidden');
    };
    if (shown('enhanced-loading')) return 'loading';
    if (shown('enhanced-empty')) return 'empty';
    if (shown('enhanced-results-container')) return 'results';
    return 'none';
  }

  it('a ?q= url arrives with its search already run', async () => {
    // an artist page with no provider page to open sends its name here
    const asked: string[] = [];
    server.use(
      http.post('/api/enhanced-search', async ({ request }) => {
        const body = (await request.json()) as { query?: string };
        asked.push(body.query ?? '');
        return HttpResponse.json({ spotify_albums: [{ id: 'a1', name: 'Kyougen' }] });
      }),
      http.post('/api/labels/search', () => HttpResponse.json({ labels: [] })),
      http.post('/api/enhanced-search/library-check', () => HttpResponse.json({})),
    );

    renderRoute('/search?q=Ado');

    await waitFor(() => expect(asked).toContain('Ado'), { timeout: 3000 });
    expect((await screen.findAllByText('Kyougen')).length).toBeGreaterThan(0);
    expect((document.getElementById('enhanced-search-input') as HTMLInputElement).value).toBe(
      'Ado',
    );
  });

  it('names the source it is searching while the request is in flight', async () => {
    let settle: (() => void) | null = null;
    server.use(
      http.post('/api/enhanced-search', () => {
        return new Promise<Response>((resolve) => {
          settle = () => resolve(HttpResponse.json({ spotify_albums: [] }));
        });
      }),
      http.post('/api/enhanced-search/library-check', () => HttpResponse.json({})),
    );

    renderRoute('/search');
    await settled();
    type('aphex twin');

    // The text names the ACTIVE source rather than a hardcoded "Spotify", and
    // the loading body is the one on screen.
    await screen.findByText('Searching Spotify…', undefined, { timeout: 3000 });
    await waitFor(() => expect(visibleBody()).toBe('loading'));
    act(() => settle?.());
  });

  it('#2051: All sources asks them all, shows each release once, and opens it where it came from', async () => {
    const asked: string[] = [];
    let detailUrl = '';
    let settleMb: (() => void) | null = null;
    server.use(
      http.get('/api/settings/config-status', () =>
        HttpResponse.json({
          spotify: { configured: true },
          itunes: { configured: true },
          deezer: { configured: true },
          soulseek: { configured: true },
        }),
      ),
      http.post('/api/enhanced-search', async ({ request }) => {
        const { source } = (await request.json()) as { source: string };
        asked.push(source);
        const kidA = (id: string) => ({
          spotify_albums: [{ id, name: 'Kid A', artist: 'Radiohead', album_type: 'album', source }],
        });
        if (source === 'deezer') return HttpResponse.json(kidA('dz-1'));
        if (source === 'itunes') return HttpResponse.json(kidA('it-1'));
        if (source === 'spotify') return HttpResponse.json({ spotify_albums: [] });
        if (source === 'musicbrainz') {
          return new Promise<Response>((resolve) => {
            settleMb = () => resolve(HttpResponse.json({ spotify_albums: [] }));
          });
        }
        return HttpResponse.json({});
      }),
      http.post('/api/labels/search', () => HttpResponse.json({ labels: [] })),
      http.post('/api/enhanced-search/library-check', () => HttpResponse.json({})),
      http.get('/api/spotify/album/:id', ({ request }) => {
        detailUrl = new URL(request.url).pathname + new URL(request.url).search;
        return HttpResponse.json({ tracks: [] });
      }),
    );

    renderRoute('/search');
    await settled();
    fireEvent.click(screen.getByRole('button', { name: /Search with/ }));
    fireEvent.click(document.querySelector('[role="menuitemradio"][data-source="all"]')!);
    type('radiohead');

    await waitFor(() => expect(visibleBody()).toBe('results'), { timeout: 3000 });
    // every source was asked once, each as itself
    expect([...asked].sort()).toEqual(['amazon', 'deezer', 'itunes', 'musicbrainz', 'spotify']);
    // two sources returned Kid A: one card, saying both, led by the picker's order
    const cards = [...document.querySelectorAll('[role="button"][aria-label="Kid A"]')];
    expect(cards).toHaveLength(1);
    expect(
      screen.getByRole('img', { name: 'From Apple Music. Also on Deezer' }),
    ).toBeInTheDocument();
    // one source is still out: the page says which, and is already usable
    const status = document.getElementById('enh-unified-status')!;
    expect(status.textContent).toContain('4 of 5 sources answered');
    expect(status.textContent).toContain('Still searching MusicBrainz');

    fireEvent.click(cards[0]);
    // the card's own source, not "all": an id only means anything where it came from
    await waitFor(() => expect(detailUrl).toContain('/api/spotify/album/it-1'));
    expect(detailUrl).toContain('source=itunes');

    act(() => settleMb?.());
    await waitFor(() =>
      expect(document.getElementById('enh-unified-status')!.textContent).toBe(
        'From 5 sources. The same release from several shows once.',
      ),
    );
  });

  it('shows the results body once they land', async () => {
    server.use(
      http.post('/api/enhanced-search', () =>
        HttpResponse.json({ spotify_albums: [{ id: 'a1', name: 'Drukqs' }] }),
      ),
      http.post('/api/labels/search', () => HttpResponse.json({ labels: [] })),
      http.post('/api/enhanced-search/library-check', () => HttpResponse.json({})),
    );

    renderRoute('/search');
    await settled();
    type('aphex twin');

    await waitFor(() => expect(visibleBody()).toBe('results'), { timeout: 3000 });
    expect(screen.getAllByText('Drukqs').length).toBeGreaterThan(0);
    expect(document.getElementById('enhanced-dropdown')?.className).not.toContain('hidden');
  });

  it('says so when a settled search found nothing', async () => {
    server.use(
      http.post('/api/enhanced-search', () => HttpResponse.json({ spotify_albums: [] })),
      http.post('/api/enhanced-search/library-check', () => HttpResponse.json({})),
    );

    renderRoute('/search');
    await settled();

    type('nothing at all');
    await waitFor(() => expect(visibleBody()).toBe('empty'), { timeout: 3000 });
  });

  it('keeps results through an outside click, and drops them when the box is cleared', async () => {
    // results are the page now, not a dropdown: a stray click must not throw
    // them away. the clear button is how you put them down.
    server.use(
      http.post('/api/enhanced-search', () =>
        HttpResponse.json({ spotify_albums: [{ id: 'a1', name: 'Drukqs' }] }),
      ),
      http.post('/api/labels/search', () => HttpResponse.json({ labels: [] })),
      http.post('/api/enhanced-search/library-check', () => HttpResponse.json({})),
    );

    renderRoute('/search');
    await settled();
    type('aphex twin');
    await screen.findAllByText('Drukqs');

    act(() => {
      document.body.click();
    });
    expect(document.getElementById('enhanced-dropdown')?.className ?? '').not.toContain('hidden');

    act(() => (document.getElementById('enhanced-cancel-btn') as HTMLButtonElement).click());
    await waitFor(() =>
      expect(document.getElementById('enhanced-dropdown')?.className).toContain('hidden'),
    );
  });

  it('sends a pasted link to the id lookup, not the text search', async () => {
    const searched: string[] = [];
    const looked: string[] = [];
    server.use(
      http.post('/api/enhanced-search', async ({ request }) => {
        searched.push(((await request.json()) as { query: string }).query);
        return HttpResponse.json({});
      }),
      http.post('/api/enhanced-search/by-id', async ({ request }) => {
        looked.push(((await request.json()) as { query: string }).query);
        return HttpResponse.json({ available: false, message: 'nope' });
      }),
    );
    window.showToast = vi.fn();

    renderRoute('/search');
    await settled();
    type('https://open.spotify.com/album/4LH4d3cOWNNsVw41Gqt2kv');

    await waitFor(
      () => expect(looked).toEqual(['https://open.spotify.com/album/4LH4d3cOWNNsVw41Gqt2kv']),
      {
        timeout: 3000,
      },
    );
    expect(searched).toEqual([]);
    expect(window.showToast).toHaveBeenCalledWith('nope', 'warning');
  });
});

describe('the global widget handoff', () => {
  /** Record every basic search the page actually runs. */
  function watchBasicSearches() {
    const queries: string[] = [];
    server.use(
      http.post('/api/search', async ({ request }) => {
        queries.push(((await request.json()) as { query: string }).query);
        return HttpResponse.json({ results: [] });
      }),
    );
    return queries;
  }

  it('runs the basic search ONCE, not once per path into it', async () => {
    // Three ways to trigger it converge here: this sync, the icon click the
    // widget makes next, and the debounce catching up. Only the click should
    // search — the vanilla's equivalent line is a plain state assignment
    // (downloads.js:5729-5731), and every extra call is another slskd search.
    const queries = watchBasicSearches();

    renderRoute('/search');
    await settled();

    act(() => {
      window._searchPageSetQuery?.('aphex twin');
    });
    // The sync alone must not search.
    expect(queries).toEqual([]);

    // Now the widget's icon click, which is the part that does.
    const icon = document.querySelector('#enh-source-row [data-source="soulseek"]');
    await act(async () => {
      (icon as HTMLButtonElement).click();
    });
    await waitFor(() => expect(queries).toEqual(['aphex twin']));

    // And the debounce does not add a second: the sync never touched the
    // enhanced input, so there is nothing pending.
    await act(async () => {
      await new Promise((r) => setTimeout(r, SEARCH_DEBOUNCE_MS + 200));
    });
    expect(queries).toEqual(['aphex twin']);
  });

  it('hands the widget’s query to basic search, not a remembered one', async () => {
    // The page keeps its query across navigation, so without the sync the icon
    // click would search whatever was last looked up here.
    const queries = watchBasicSearches();

    renderRoute('/search');
    await settled();

    act(() => {
      window._searchPageSetQuery?.('from the widget');
    });
    const icon = document.querySelector('#enh-source-row [data-source="soulseek"]');
    await act(async () => {
      (icon as HTMLButtonElement).click();
    });

    await waitFor(() => expect(queries).toEqual(['from the widget']));
    // The input shows what was searched, so the results are not sitting under
    // somebody else's query.
    const basicInput = document.getElementById('downloads-search-input') as HTMLInputElement;
    expect(basicInput.value).toBe('from the widget');
  });

  it('hands the query over when the sync and the click land in the same tick (#1294)', async () => {
    // the wishlist's "search manually" and the widget call the sync and click
    // the icon back to back, no render in between. the click read the query
    // from before the sync, so the basic box came up empty.
    const queries = watchBasicSearches();

    renderRoute('/search');
    await settled();

    await act(async () => {
      window._searchPageSetQuery?.('a perfect circle the noose');
      (
        document.querySelector('#enh-source-row [data-source="soulseek"]') as HTMLButtonElement
      ).click();
    });

    await waitFor(() => expect(queries).toEqual(['a perfect circle the noose']));
    const basicInput = document.getElementById('downloads-search-input') as HTMLInputElement;
    expect(basicInput.value).toBe('a perfect circle the noose');
  });

  it('switches to the basic panel without searching when there is no query', async () => {
    // Clicking Soulseek on a page nobody has typed into should show the panel,
    // not scold the user for an empty search.
    const queries = watchBasicSearches();

    renderRoute('/search');
    await settled();

    const icon = document.querySelector('#enh-source-row [data-source="soulseek"]');
    await act(async () => {
      (icon as HTMLButtonElement).click();
    });

    const section = document.getElementById('basic-search-section') as HTMLElement;
    await waitFor(() => expect(section.classList.contains('active')).toBe(true));
    expect(queries).toEqual([]);
  });
});

describe('where a result card points', () => {
  function type(value: string) {
    const input = document.getElementById('enhanced-search-input') as HTMLInputElement;
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value')!.set as (
      v: string,
    ) => void;
    act(() => {
      setter.call(input, value);
      input.dispatchEvent(new Event('input', { bubbles: true }));
    });
  }

  it('sends an owned artist to its Library V2 page and a found one to the artist page', async () => {
    // The href IS the feature. The first version guessed `/artist-detail/<id>`,
    // which matches no route and resolves to nothing — clicking an artist did
    // nothing at all, and no test noticed.
    //
    // An owned artist links straight to Library V2; `releases`, `releaseView`
    // and `header` are what make an arrival from search show the full
    // discography as cards under the rich header (ldp-05) instead of the
    // in-library defaults. A found one opens upstream's artist page under the
    // source it came from, which checks the catalogue itself.
    server.use(
      http.post('/api/enhanced-search', () =>
        HttpResponse.json({
          db_artists: [{ id: 7, name: 'Owned Artist', library_v2_id: 7 }],
          spotify_artists: [{ id: 'sp1', name: 'Found Artist', source: 'spotify' }],
        }),
      ),
      http.post('/api/labels/search', () => HttpResponse.json({ labels: [] })),
      http.post('/api/enhanced-search/library-check', () => HttpResponse.json({})),
      http.get('/api/artist/:id/image', () => HttpResponse.json({ success: false })),
    );

    renderRoute('/search');
    await settled();
    type('aphex twin');

    // the face and the top result's button both link home
    await screen.findAllByText('Owned Artist', undefined, { timeout: 3000 });
    const faces = document.querySelectorAll('#enh-spotify-artists-section a');
    expect(faces[0].textContent).toContain('Owned Artist');
    expect(faces[0].getAttribute('href')).toBe(
      '/library?artist=7&releases=all&releaseView=cards&header=rich&immersive=true',
    );
    expect(screen.getByRole('link', { name: 'Open artist' })).toHaveAttribute(
      'href',
      '/library?artist=7&releases=all&releaseView=cards&header=rich&immersive=true',
    );

    const found = screen.getByText('Found Artist');
    expect(found.closest('a')?.getAttribute('href')).toBe(
      '/library?view=discovery&immersive=true&discover=spotify%3Asp1&discoverName=Found+Artist',
    );
  });

  it('falls back to the redirect route when an owned card has no catalogue id', async () => {
    // _build_db_artists always sets library_v2_id, so this is the shape that
    // should not happen — but inventing a v2 id would 404 the page, and the
    // legacy route still resolves it, so the fallback has to stay reachable.
    server.use(
      http.post('/api/enhanced-search', () =>
        HttpResponse.json({ db_artists: [{ id: 42, name: 'Idless Artist' }] }),
      ),
      http.post('/api/labels/search', () => HttpResponse.json({ labels: [] })),
      http.post('/api/enhanced-search/library-check', () => HttpResponse.json({})),
      http.get('/api/artist/:id/image', () => HttpResponse.json({ success: false })),
    );

    renderRoute('/search');
    await settled();
    type('idless');

    await screen.findAllByText('Idless Artist', undefined, { timeout: 3000 });
    const faces = document.querySelectorAll('#enh-spotify-artists-section a');
    expect(faces[0].getAttribute('href')).toBe('/library?view=discovery&immersive=true&artist=42');
    expect(screen.getByRole('link', { name: 'Open artist' })).toHaveAttribute(
      'href',
      '/library?view=discovery&immersive=true&artist=42',
    );
  });

  it('links a label to /label-detail/<id>', async () => {
    server.use(
      http.post('/api/enhanced-search', () =>
        HttpResponse.json({ spotify_albums: [{ id: 'a1', name: 'Drukqs', artist: 'Aphex Twin' }] }),
      ),
      http.post('/api/labels/search', () =>
        HttpResponse.json({ labels: [{ id: 'l1', name: 'Warp' }] }),
      ),
      http.post('/api/enhanced-search/library-check', () => HttpResponse.json({})),
    );

    renderRoute('/search');
    await settled();
    type('warp');

    const label = await screen.findByText('Warp', undefined, { timeout: 3000 });
    expect(label.closest('a')?.getAttribute('href')).toBe('/label-detail/l1?name=Warp');
  });

  describe('your own albums and songs', () => {
    const bootleg = {
      id: 31,
      title: 'Live at the Garage',
      album_type: 'live',
      year: 1995,
      artist_id: 7,
      artist_name: 'Radiohead',
      track_count: 9,
      tracks_present: 9,
    };
    const asked: string[] = [];
    beforeEach(() => {
      asked.length = 0;
      server.use(
        http.get('/api/library/v2/quick-search', ({ request }) => {
          const params = new URL(request.url).searchParams;
          asked.push(`${params.get('q')} ${params.get('artists')}`);
          return HttpResponse.json({ success: true, albums: [bootleg], songs: [] });
        }),
        http.post('/api/labels/search', () => HttpResponse.json({ labels: [] })),
        http.post('/api/enhanced-search/library-check', () => HttpResponse.json({})),
      );
    });
    const search = async () => {
      renderRoute('/search');
      await settled();
      type('garage');
    };

    it('shows while the source is still looking', async () => {
      server.use(http.post('/api/enhanced-search', () => new Promise<Response>(() => {})));
      await search();
      expect(await screen.findByRole('link', { name: 'Live at the Garage' })).toBeInTheDocument();
      expect(screen.getByText('Searching Spotify…')).toBeInTheDocument();
      expect(asked).toEqual(['garage 0']);
    });

    it('shows when the source has nothing, which then says "nothing else"', async () => {
      server.use(
        http.post('/api/enhanced-search', () => HttpResponse.json({ spotify_albums: [] })),
      );
      await search();
      expect(await screen.findByText('Nothing else for “garage”')).toBeInTheDocument();
      expect(screen.getByRole('link', { name: 'Live at the Garage' })).toBeInTheDocument();
    });

    it('sits on its own pill once the source answered, and is read again after a library switch', async () => {
      server.use(
        http.post('/api/enhanced-search', () =>
          HttpResponse.json({
            spotify_albums: [{ id: 'a1', name: 'Garage Inc.', artist: 'Metallica' }],
          }),
        ),
      );
      await search();
      expect(await screen.findByRole('button', { name: 'In your library1' })).toBeInTheDocument();
      expect(screen.getAllByRole('link', { name: 'Live at the Garage' })).toHaveLength(1);
      act(() => void window.dispatchEvent(new Event(SHELL_LIBRARY_SCOPE_CHANGED_EVENT)));
      await waitFor(() => expect(asked).toEqual(['garage 0', 'garage 0']));
    });

    it('is not asked for on a profile without the library', async () => {
      window.SoulSyncWebShellBridge = createShellBridge({
        isPageAllowed: vi.fn((page) => page !== 'library'),
      });
      server.use(
        http.post('/api/enhanced-search', () =>
          HttpResponse.json({
            spotify_albums: [{ id: 'a1', name: 'Garage Inc.', artist: 'Metallica' }],
          }),
        ),
      );
      await search();
      expect((await screen.findAllByText('Garage Inc.')).length).toBeGreaterThan(0);
      expect(asked).toEqual([]);
    });
  });

  it('names the files source it is searching, not always soulseek (#1313)', async () => {
    // the wishlist's "search manually" lands on files mode. with deezer as the
    // download source the header still said "Raw files from Soulseek".
    server.use(
      http.get('/api/search/sources', () =>
        HttpResponse.json({
          mode: 'deezer_dl',
          sources: [{ name: 'deezer_dl', display_name: 'Deezer' }],
        }),
      ),
    );
    renderRoute('/search');
    await settled();

    const icon = document.querySelector('#enh-source-row [data-source="soulseek"]');
    act(() => (icon as HTMLButtonElement).click());

    expect(
      await screen.findByText('Files straight from Deezer, grabbed as they come'),
    ).toBeTruthy();
    expect(screen.queryByText('Raw files from Soulseek, grabbed exactly as shared')).toBeNull();
  });

  it('keeps the soulseek wording when soulseek is the files source', async () => {
    renderRoute('/search');
    await settled();

    const icon = document.querySelector('#enh-source-row [data-source="soulseek"]');
    act(() => (icon as HTMLButtonElement).click());

    expect(
      await screen.findByText('Raw files from Soulseek, grabbed exactly as shared'),
    ).toBeTruthy();
  });
});
