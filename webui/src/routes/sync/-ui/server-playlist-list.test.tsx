/**
 * The server tab's list + disambiguation, against pages-extra.js 12-243.
 * Classes and copy are asserted as literals — they are the vanilla's.
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { useLayoutEffect, useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import {
  LinkServerUserPrompt,
  OtherOwnersBlock,
  ServerDisambigModal,
  ServerPlaylistList,
} from './server-playlist-list';

let responder: (url: string) => unknown = () => ({});

function stubFetch(): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => new Response(JSON.stringify(responder(url)))),
  );
}

const SERVER = {
  success: true,
  server_type: 'plex',
  playlists: [
    { id: '1', name: 'Road Trip', track_count: 40 },
    { id: '2', name: 'Deep Cuts', track_count: 12 },
  ],
};

/** Two mirrored rows for one server playlist — the state that disambiguates. */
function stubTwoMatches(): void {
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string) => {
      if (url === '/api/server/playlists') return new Response(JSON.stringify(SERVER));
      if (url === '/api/mirrored-playlists') {
        return new Response(
          JSON.stringify([
            { id: 9, name: 'Road Trip', source: 'spotify', track_count: 40, owner: 'boulder' },
            { id: 10, name: 'Road Trip', source: 'tidal', track_count: 38 },
          ]),
        );
      }
      if (url === '/api/mirrored-playlists/10') {
        return new Response(JSON.stringify({ id: 10, name: 'Road Trip', source: 'tidal' }));
      }
      return new Response(JSON.stringify([]));
    }),
  );
}

beforeEach(() => {
  stubFetch();
  vi.stubGlobal('showToast', vi.fn());
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe('ServerPlaylistList', () => {
  it('splits into the two sections with the vanilla headers and counts', async () => {
    responder = (url) =>
      url === '/api/server/playlists'
        ? SERVER
        : url === '/api/mirrored-playlists'
          ? [{ name: 'Road Trip' }]
          : [];
    render(<ServerPlaylistList onOpenCompare={vi.fn()} />);
    await waitFor(() => expect(screen.getByText('Road Trip')).toBeInTheDocument());

    expect(screen.getByText('Synced Playlists')).toBeInTheDocument();
    expect(screen.getByText('Other Server Playlists')).toBeInTheDocument();
    expect(document.querySelectorAll('.server-pl-section')).toHaveLength(2);
    expect(document.querySelector('.server-pl-section-unsynced')).not.toBeNull();
    // The synced card gets the badge and the 'Open Editor' action.
    expect(screen.getByText('Synced')).toBeInTheDocument();
    expect(screen.getByText('Open Editor')).toBeInTheDocument();
    expect(screen.getByText('View Tracks')).toBeInTheDocument();
    expect(document.querySelector('.server-pl-unsynced')).not.toBeNull();
    // The title takes the server type (76-78).
    expect(document.querySelector('#server-tab-title')?.textContent).toBe(
      'Server Playlists (Plex)',
    );
  });

  it('numbers the Other grid AFTER the synced one, so hues never restart (145)', async () => {
    responder = (url) =>
      url === '/api/server/playlists'
        ? SERVER
        : url === '/api/mirrored-playlists'
          ? [{ name: 'Road Trip' }]
          : [];
    render(<ServerPlaylistList onOpenCompare={vi.fn()} />);
    await waitFor(() => expect(screen.getByText('Deep Cuts')).toBeInTheDocument());
    const cards = document.querySelectorAll('.server-pl-card');
    expect((cards[0] as HTMLElement).style.getPropertyValue('--card-hue')).toBe('200');
    // index 1, not 0 — the second section continues the count.
    expect((cards[1] as HTMLElement).style.getPropertyValue('--card-hue')).toBe('237');
  });

  it('renders the placeholder the backend sent, not a generic one (54-56)', async () => {
    responder = (url) =>
      url === '/api/server/playlists' ? { success: false, error: 'Plex unreachable' } : [];
    render(<ServerPlaylistList onOpenCompare={vi.fn()} />);
    await waitFor(() => expect(screen.getByText('Plex unreachable')).toBeInTheDocument());
  });

  it('says which server is not connected, and an admin gets the way to its settings', async () => {
    responder = (url) =>
      url === '/api/server/playlists'
        ? { success: false, not_connected: true, error: "Plex isn't connected." }
        : [];
    window.getCurrentProfileContext = () => ({ profileId: 1, isAdmin: true }) as never;
    const { unmount } = render(<ServerPlaylistList onOpenCompare={vi.fn()} />);
    await waitFor(() => expect(screen.getByText(/Plex isn't connected\./)).toBeInTheDocument());
    expect(document.querySelector('#server-tab-title')?.textContent).toBe('Server Playlists');
    expect(screen.getByRole('link', { name: 'Media server settings' })).toHaveAttribute(
      'href',
      '/settings?tab=connections&view=services',
    );
    unmount();
    // the settings are closed to everyone else
    window.getCurrentProfileContext = () => ({ profileId: 2, isAdmin: false }) as never;
    render(<ServerPlaylistList onOpenCompare={vi.fn()} />);
    await waitFor(() => expect(screen.getByText(/Plex isn't connected\./)).toBeInTheDocument());
    expect(screen.queryByRole('link')).toBeNull();
    delete window.getCurrentProfileContext;
  });

  it('any other trouble has no link to the settings', async () => {
    responder = (url) =>
      url === '/api/server/playlists' ? { success: false, error: 'Plex is busy' } : [];
    render(<ServerPlaylistList onOpenCompare={vi.fn()} />);
    await waitFor(() => expect(screen.getByText('Plex is busy')).toBeInTheDocument());
    expect(screen.queryByRole('link')).toBeNull();
  });

  it('has its own copy for an empty server (80-82)', async () => {
    responder = (url) => (url === '/api/server/playlists' ? { success: true, playlists: [] } : []);
    render(<ServerPlaylistList onOpenCompare={vi.fn()} />);
    await waitFor(() =>
      expect(screen.getByText('No playlists found on your media server.')).toBeInTheDocument(),
    );
  });

  it('one mirrored match opens compare directly (172-174)', async () => {
    const onOpenCompare = vi.fn();
    responder = (url) =>
      url === '/api/server/playlists'
        ? SERVER
        : url === '/api/mirrored-playlists'
          ? [{ id: 9, name: 'Road Trip', source: 'spotify' }]
          : [];
    render(<ServerPlaylistList onOpenCompare={onOpenCompare} />);
    await waitFor(() => expect(screen.getByText('Road Trip')).toBeInTheDocument());
    fireEvent.click(screen.getByText('Road Trip'));
    await waitFor(() => expect(onOpenCompare).toHaveBeenCalled());
    expect(onOpenCompare.mock.calls[0][1]).toMatchObject({ id: 9 });
  });

  it('no mirrored match opens the server-only view with null (175-177)', async () => {
    const onOpenCompare = vi.fn();
    responder = (url) => (url === '/api/server/playlists' ? SERVER : []);
    render(<ServerPlaylistList onOpenCompare={onOpenCompare} />);
    await waitFor(() => expect(screen.getByText('Deep Cuts')).toBeInTheDocument());
    fireEvent.click(screen.getByText('Deep Cuts'));
    await waitFor(() => expect(onOpenCompare).toHaveBeenCalled());
    expect(onOpenCompare.mock.calls[0][1]).toBeNull();
  });

  it('several matches disambiguate, then RE-FETCH the pick (185-243)', async () => {
    const onOpenCompare = vi.fn();
    const urls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        urls.push(url);
        if (url === '/api/server/playlists') return new Response(JSON.stringify(SERVER));
        if (url === '/api/mirrored-playlists') {
          return new Response(
            JSON.stringify([
              { id: 9, name: 'Road Trip', source: 'spotify', track_count: 40, owner: 'boulder' },
              { id: 10, name: 'Road Trip', source: 'tidal', track_count: 38 },
            ]),
          );
        }
        if (url === '/api/mirrored-playlists/10') {
          return new Response(JSON.stringify({ id: 10, name: 'Road Trip', source: 'tidal' }));
        }
        return new Response(JSON.stringify([]));
      }),
    );
    render(<ServerPlaylistList onOpenCompare={onOpenCompare} />);
    await waitFor(() => expect(screen.getByText('Road Trip')).toBeInTheDocument());
    fireEvent.click(screen.getByText('Road Trip'));

    await waitFor(() => expect(document.querySelector('#server-disambig-overlay')).not.toBeNull());
    // The vanilla's exact subtitle (191).
    expect(document.querySelector('#server-disambig-subtitle')?.textContent).toBe(
      '“Road Trip” was found on 2 sources. Which one do you want to compare against?',
    );
    // This tab's OWN icon table (193) — spotify is a green circle here.
    expect(document.querySelectorAll('.server-disambig-icon')[0].textContent).toBe('🟢');
    expect(document.querySelectorAll('.server-disambig-icon')[1].textContent).toBe('🌊');
    expect(screen.getByText('by boulder')).toBeInTheDocument();
    expect(screen.getByText('40 tracks')).toBeInTheDocument();

    fireEvent.click(document.querySelectorAll('.server-disambig-card')[1]);
    await waitFor(() => expect(onOpenCompare).toHaveBeenCalled());
    // The pick is re-fetched in full, not passed straight through (237-239).
    expect(urls).toContain('/api/mirrored-playlists/10');
    expect(onOpenCompare.mock.calls[0][1]).toMatchObject({ id: 10, source: 'tidal' });
    expect(document.querySelector('#server-disambig-overlay')).toBeNull();
  });

  it('gives the disambiguation its header, title and close button', async () => {
    // Found by a class sweep, not by a test: the port opened straight onto the
    // subtitle, so this modal had NO title and NO close button, and the
    // subtitle carried its id but not its class. Every test in this file
    // passed — they drive it by id and by `.server-disambig-card`, and a modal
    // with no chrome still disambiguates perfectly.
    const onOpenCompare = vi.fn();
    stubTwoMatches();
    render(<ServerPlaylistList onOpenCompare={onOpenCompare} />);
    await waitFor(() => expect(screen.getByText('Road Trip')).toBeInTheDocument());
    fireEvent.click(screen.getByText('Road Trip'));
    await waitFor(() => expect(document.querySelector('#server-disambig-overlay')).not.toBeNull());

    const header = document.querySelector('.server-disambig-modal > .server-disambig-header');
    expect(header, 'the header box is what puts the × opposite the title').not.toBeNull();
    expect(header?.querySelector('h3.server-disambig-title')?.textContent).toBe(
      'Multiple Sources Found',
    );
    // The id ALONE is what the port had — the class is what styles it.
    const subtitle = document.querySelector('#server-disambig-subtitle');
    expect(subtitle?.classList.contains('server-disambig-subtitle')).toBe(true);
    expect(subtitle?.tagName).toBe('P');

    const close = header?.querySelector('button.server-disambig-close');
    expect(close, 'no × button at all').not.toBeNull();
    fireEvent.click(close as Element);
    await waitFor(() => expect(document.querySelector('#server-disambig-overlay')).toBeNull());
  });

  it('every disambiguation class it renders exists in the stylesheet', async () => {
    const css = readFileSync(resolve(process.cwd(), 'static/style.css'), 'utf8');
    stubTwoMatches();
    render(<ServerPlaylistList onOpenCompare={vi.fn()} />);
    await waitFor(() => expect(screen.getByText('Road Trip')).toBeInTheDocument());
    fireEvent.click(screen.getByText('Road Trip'));
    await waitFor(() => expect(document.querySelector('#server-disambig-overlay')).not.toBeNull());

    // Harvested, not listed — the hand-written variant of this check is what
    // let the header, title and close button go missing in the first place.
    const emitted = new Set<string>();
    for (const node of document.querySelectorAll(
      '#server-disambig-overlay, #server-disambig-overlay *',
    )) {
      for (const c of node.classList) {
        if (c.startsWith('server-disambig-')) emitted.add(c);
      }
    }
    expect(emitted.size).toBeGreaterThan(5);
    /**
     * One exemption, verified rather than assumed: `.server-disambig-list` has
     * ZERO rules in style.css. It is a DOM hook — the vanilla addresses it as
     * `#server-disambig-list` (pages-extra.js 187) and lets
     * `.server-disambig-modal`'s own layout position it. Reproducing the class
     * is faithful to the markup; requiring a rule for it would be asserting a
     * stylesheet that has never existed.
     */
    emitted.delete('server-disambig-list');
    for (const c of emitted) {
      expect(new RegExp(`\\.${c}[\\s,:{.\\[]`).test(css), `.${c} is not in static/style.css`).toBe(
        true,
      );
    }
  });

  it('Escape and the backdrop both close the disambiguation (220-222)', async () => {
    responder = (url) =>
      url === '/api/server/playlists'
        ? SERVER
        : url === '/api/mirrored-playlists'
          ? [
              { id: 9, name: 'Road Trip' },
              { id: 10, name: 'Road Trip' },
            ]
          : [];
    render(<ServerPlaylistList onOpenCompare={vi.fn()} />);
    await waitFor(() => expect(screen.getByText('Road Trip')).toBeInTheDocument());
    fireEvent.click(screen.getByText('Road Trip'));
    await waitFor(() => expect(document.querySelector('#server-disambig-overlay')).not.toBeNull());
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(document.querySelector('#server-disambig-overlay')).toBeNull());

    fireEvent.click(screen.getByText('Road Trip'));
    await waitFor(() => expect(document.querySelector('#server-disambig-overlay')).not.toBeNull());
    // A click INSIDE must not close it.
    fireEvent.click(document.querySelector('.server-disambig-modal') as Element);
    expect(document.querySelector('#server-disambig-overlay')).not.toBeNull();
    fireEvent.click(document.querySelector('#server-disambig-overlay') as Element);
    await waitFor(() => expect(document.querySelector('#server-disambig-overlay')).toBeNull());
  });

  it('keeps the vanilla refresh-button id and refetches', async () => {
    const calls: string[] = [];
    vi.stubGlobal(
      'fetch',
      vi.fn(async (url: string) => {
        calls.push(url);
        return new Response(JSON.stringify(url === '/api/server/playlists' ? SERVER : []));
      }),
    );
    render(<ServerPlaylistList onOpenCompare={vi.fn()} />);
    await waitFor(() => expect(screen.getByText('Road Trip')).toBeInTheDocument());
    const before = calls.filter((u) => u === '/api/server/playlists').length;
    expect(document.querySelector('#server-refresh-btn')).not.toBeNull();
    fireEvent.click(screen.getByText('🔄 Refresh'));
    await waitFor(() =>
      expect(calls.filter((u) => u === '/api/server/playlists').length).toBe(before + 1),
    );
  });
});

describe('ServerPlaylistList by owner (#1414)', () => {
  const ADMIN = {
    success: true,
    server_type: 'navidrome',
    scope: 'admin',
    playlists: [{ id: '1', name: 'Discover Weekly', track_count: 30 }],
    others: [
      {
        owner: 'thomas',
        profile: 'ThomasClan',
        playlists: [{ id: '7', name: 'Discover Weekly', track_count: 30, owner: 'thomas' }],
      },
      { owner: 'guest', profile: null, playlists: [{ id: '8', name: 'Party', track_count: 51 }] },
    ],
  };

  it('gives the admin everyone else, grouped by owner', async () => {
    responder = (url) => (url === '/api/server/playlists' ? ADMIN : []);
    render(<ServerPlaylistList onOpenCompare={vi.fn()} />);
    await waitFor(() => expect(screen.getByText('Everyone else')).toBeInTheDocument());
    expect(screen.getByText('ThomasClan · thomas')).toBeInTheDocument();
    expect(screen.getByText('No SoulSync profile · guest')).toBeInTheDocument();
    expect(screen.getByText('Admin only')).toBeInTheDocument();
  });

  it("opens someone else's playlist on its own, never matched to the admin's mirror", async () => {
    const onOpenCompare = vi.fn();
    responder = (url) =>
      url === '/api/server/playlists'
        ? ADMIN
        : url === '/api/mirrored-playlists'
          ? [{ id: 9, name: 'Discover Weekly', source: 'spotify' }]
          : [];
    render(<ServerPlaylistList onOpenCompare={onOpenCompare} />);
    await waitFor(() => expect(screen.getByText('Everyone else')).toBeInTheDocument());
    const theirs = document.querySelectorAll('.server-pl-others .server-pl-card')[0] as HTMLElement;
    fireEvent.click(theirs);
    await waitFor(() => expect(onOpenCompare).toHaveBeenCalled());
    expect(onOpenCompare.mock.calls[0][0]).toMatchObject({ id: '7' });
    expect(onOpenCompare.mock.calls[0][1]).toBeNull();
  });

  it('asks a shared-account profile to link its server user, even with nothing synced', async () => {
    const open = vi.fn();
    vi.stubGlobal('openPersonalSettings', open);
    responder = (url) =>
      url === '/api/server/playlists'
        ? { success: true, server_type: 'navidrome', scope: 'shared', playlists: [], others: [] }
        : [];
    render(<ServerPlaylistList onOpenCompare={vi.fn()} />);
    await waitFor(() =>
      expect(
        screen.getByText('Link your Navidrome login to see your playlists'),
      ).toBeInTheDocument(),
    );
    expect(screen.queryByText('No playlists found on your media server.')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Link Navidrome login' }));
    expect(open).toHaveBeenCalled();
  });

  it('every class the owner view renders exists in the stylesheet', async () => {
    const css = readFileSync(resolve(process.cwd(), 'static/style.css'), 'utf8');
    responder = (url) => (url === '/api/server/playlists' ? ADMIN : []);
    const { unmount } = render(<ServerPlaylistList onOpenCompare={vi.fn()} />);
    await waitFor(() => expect(screen.getByText('Everyone else')).toBeInTheDocument());
    unmount();
    responder = (url) =>
      url === '/api/server/playlists'
        ? { success: true, server_type: 'plex', scope: 'shared', playlists: [], others: [] }
        : [];
    render(<ServerPlaylistList onOpenCompare={vi.fn()} />);
    await waitFor(() => expect(document.querySelector('.server-pl-link-prompt')).not.toBeNull());
    for (const c of [
      'server-pl-others',
      'server-pl-admin-only',
      'server-pl-others-note',
      'server-pl-owner-group',
      'server-pl-owner-chip',
      'server-pl-link-prompt',
      'server-pl-link-prompt-title',
      'server-pl-link-prompt-body',
      'server-pl-link-prompt-btn',
    ]) {
      expect(new RegExp(`\\.${c}[\\s,:{.\\[+]`).test(css), `.${c} is not in static/style.css`).toBe(
        true,
      );
    }
  });
});

describe('ServerDisambigModal — direct (185-223)', () => {
  const NOW = Date.UTC(2026, 7, 6, 12, 0, 0);
  const CANDIDATES = [
    {
      id: 9,
      name: 'Road Trip',
      source: 'spotify',
      track_count: 40,
      owner: 'boulder',
      mirrored_at: '2026-08-06T11:00:00Z',
    },
    { id: 10, name: 'Road Trip', source: 'navidrome', track_count: 0 },
  ];

  it('accepts Escape as soon as the overlay is visible', () => {
    function CloseImmediately() {
      const [open, setOpen] = useState(true);
      // Match a key arriving after the overlay commits, before passive effects.
      useLayoutEffect(() => {
        document.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape', bubbles: true }));
      }, []);
      return open ? (
        <ServerDisambigModal
          playlistName="Road Trip"
          candidates={CANDIDATES}
          now={NOW}
          onClose={() => setOpen(false)}
          onPick={vi.fn()}
        />
      ) : (
        <p>Selection closed</p>
      );
    }

    render(<CloseImmediately />);
    expect(screen.getByText('Selection closed')).toBeInTheDocument();
    expect(document.querySelector('#server-disambig-overlay')).toBeNull();
  });

  it('uses ITS icon table, with the clipboard for anything unlisted (193, 196)', () => {
    render(
      <ServerDisambigModal
        playlistName="Road Trip"
        candidates={CANDIDATES}
        now={NOW}
        onClose={vi.fn()}
        onPick={vi.fn()}
      />,
    );
    const icons = document.querySelectorAll('.server-disambig-icon');
    expect(icons[0].textContent).toBe('🟢');
    // navidrome is not in this table — 196's fallback.
    expect(icons[1].textContent).toBe('📋');
  });

  it('renders the details row, omitting the owner when there is none (206)', () => {
    render(
      <ServerDisambigModal
        playlistName="Road Trip"
        candidates={CANDIDATES}
        now={NOW}
        onClose={vi.fn()}
        onPick={vi.fn()}
      />,
    );
    expect(screen.getByText('by boulder')).toBeInTheDocument();
    expect(screen.getAllByText(/by /)).toHaveLength(1);
    // 205: a missing count renders 0, not blank.
    expect(screen.getByText('0 tracks')).toBeInTheDocument();
    expect(screen.getByText('Mirrored 1h ago')).toBeInTheDocument();
  });

  it('hands back the candidate that was clicked', () => {
    const onPick = vi.fn();
    render(
      <ServerDisambigModal
        playlistName="Road Trip"
        candidates={CANDIDATES}
        now={NOW}
        onClose={vi.fn()}
        onPick={onPick}
      />,
    );
    fireEvent.click(document.querySelectorAll('.server-disambig-card')[1]);
    expect(onPick).toHaveBeenCalledWith(CANDIDATES[1]);
  });
});

describe('LinkServerUserPrompt + OtherOwnersBlock — direct (#1414)', () => {
  const GROUPS = [
    {
      owner: 'thomas',
      profile: 'ThomasClan',
      playlists: [{ id: '7', name: 'Discover Weekly', track_count: 30, owner: 'thomas' }],
    },
    {
      owner: 'guest',
      profile: null,
      playlists: [{ id: '8', name: 'Party', track_count: 51 }],
    },
  ];

  it('names the server and links in Personal Settings (220-233)', () => {
    const open = vi.fn();
    vi.stubGlobal('openPersonalSettings', open);
    render(<LinkServerUserPrompt serverType="navidrome" />);
    expect(screen.getByText('Link your Navidrome login to see your playlists')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Link Navidrome login' }));
    expect(open).toHaveBeenCalled();
  });

  it('falls back to generic copy for an unknown server type (221-222)', () => {
    render(<LinkServerUserPrompt serverType={undefined} />);
    expect(screen.getByText('Link your server login to see your playlists')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Link server login' })).toBeInTheDocument();
  });

  it('groups everyone else by owner with a running count (247-260)', () => {
    render(
      <OtherOwnersBlock groups={GROUPS} startIndex={0} serverType="navidrome" onOpen={vi.fn()} />,
    );
    expect(screen.getByText('Everyone else')).toBeInTheDocument();
    expect(document.querySelector('.server-pl-section-count')?.textContent).toBe('2');
    expect(screen.getByText('Admin only')).toBeInTheDocument();
    expect(screen.getByText('ThomasClan · thomas')).toBeInTheDocument();
    expect(screen.getByText('No SoulSync profile · guest')).toBeInTheDocument();
  });

  it('keeps numbering across groups, so hues never restart (261-263)', () => {
    render(
      <OtherOwnersBlock groups={GROUPS} startIndex={2} serverType="navidrome" onOpen={vi.fn()} />,
    );
    const cards = document.querySelectorAll('.server-pl-owner-group .server-pl-card');
    expect(cards).toHaveLength(2);
    // index 2 and 3, continuing the count — 200 + 37 per card, like the main list.
    expect((cards[0] as HTMLElement).style.getPropertyValue('--card-hue')).toBe('274');
    expect((cards[1] as HTMLElement).style.getPropertyValue('--card-hue')).toBe('311');
  });

  it("hands back the other owner's playlist untouched (280-287)", () => {
    const onOpen = vi.fn();
    render(
      <OtherOwnersBlock groups={GROUPS} startIndex={0} serverType="navidrome" onOpen={onOpen} />,
    );
    fireEvent.click(document.querySelectorAll('.server-pl-owner-group .server-pl-card')[0]);
    expect(onOpen).toHaveBeenCalledWith(GROUPS[0].playlists[0]);
  });
});
