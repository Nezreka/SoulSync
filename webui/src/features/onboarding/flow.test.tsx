/**
 * The open/close lifecycle the vanilla shell relies on, the saved draft, and
 * the ready screen's finish button.
 */

import { act, fireEvent, render, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import { browserHref, FinishSetupCard } from './checklist-card';
import { takeSetupPlaylistLink } from './handoff';
import { mountOnboardingHost, wireSetupPreviewControls } from './host';
import { Onboarding } from './onboarding';
import { emptyDraft } from './plan';
import { ReadyStep } from './steps/ready';
import { neighbours, stripSecrets, useOnboarding } from './store';

const DRAFT_KEY = 'soulsync:onboarding-draft';

beforeEach(() => {
  // the mounted host runs its own environment and discovery calls whenever a
  // session opens
  server.use(
    http.get('*/api/onboarding/environment', () =>
      HttpResponse.json({ docker: false, platform: 'linux', folders: {} }),
    ),
    http.post('*/api/onboarding/discover', () => HttpResponse.json({ found: {} })),
  );
  localStorage.clear();
  sessionStorage.clear();
  window._onSetupWizardComplete = null;
  act(() => useOnboarding.getState().close());
});

afterEach(() => {
  act(() => useOnboarding.getState().close());
});

describe('a server set to music only (#2973)', () => {
  afterEach(() => {
    delete window.SOULSYNC_MUSIC_ONLY;
  });

  it('is welcomed to a home for music', () => {
    const lead = () => {
      useOnboarding.getState().begin({});
      const { container, unmount } = render(<Onboarding />);
      const said = within(container).getByText(/^One home for your music/).textContent;
      unmount();
      return said;
    };
    expect(lead()).toContain('music, movies, TV and YouTube. Setup takes');
    window.SOULSYNC_MUSIC_ONLY = true;
    expect(lead()).toContain('One home for your music. Setup takes');
  });

  it("isn't asked what it's for", async () => {
    window.SOULSYNC_MUSIC_ONLY = true;
    const st = useOnboarding.getState();
    st.begin({ startAt: 'account' });
    st.update((d) => {
      d.account = { ...d.account, name: 'Boulder', pin: '1234' };
    });
    const view = within(render(<Onboarding />).container);
    const steps = view.getByRole('navigation', { name: 'Setup steps' });
    expect(within(steps).queryByText("What it's for")).toBeNull();
    expect(view.getByText('Step 1 of 7')).toBeInTheDocument();
    fireEvent.click(view.getByRole('button', { name: 'Continue' }));
    expect(useOnboarding.getState().step).toBe('server');
    fireEvent.click(view.getByRole('button', { name: 'Back' }));
    expect(useOnboarding.getState().step).toBe('account');
    await waitFor(() => expect(useOnboarding.getState().env).not.toBeNull());
  });

  it('a setup left open before it was set goes on with music alone', () => {
    const st = useOnboarding.getState();
    st.begin({ startAt: 'purpose' });
    st.update((d) => {
      d.purposes = ['music', 'video', 'games'];
      d.folders.library = '/music';
    });
    st.go('games');
    st.close();
    window.SOULSYNC_MUSIC_ONLY = true;
    st.begin({});
    const now = useOnboarding.getState();
    expect(now.draft.purposes).toEqual(['music']);
    expect(now.draft.folders.library).toBe('/music');
    // not on a step that's gone, with no way on or back
    expect(now.step).toBe('welcome');
    expect(neighbours('account', now.draft)).toEqual({ prev: 'welcome', next: 'server' });
  });
});

describe('the saved draft', () => {
  it('keeps unfinished sign-ins across Continue and Back only in the open wizard (#2859)', async () => {
    const st = useOnboarding.getState();
    st.begin({ startAt: 'sources' });
    const view = within(render(<Onboarding />).container);
    const click = (name: string | RegExp) => fireEvent.click(view.getByRole('button', { name }));
    const fill = (label: string, value: string) =>
      fireEvent.change(view.getByLabelText(label), { target: { value } });

    click(/^Qobuz/);
    fill('Qobuz email', 'listener@example.com');
    fill('Password', 'pending-password');
    click(/^Deezer/);
    fill('ARL token', 'pending-token');
    click('Continue');
    fireEvent.click(view.getByRole('radio', { name: /Spotify/ }));
    fill('Client secret', 'pending-secret');
    click('Back');
    expect(view.getByLabelText('Password')).toHaveValue('pending-password');
    expect(view.getByLabelText('Qobuz email')).toHaveValue('listener@example.com');
    expect(view.getByLabelText('ARL token')).toHaveValue('pending-token');
    click('Continue');
    expect(view.getByLabelText('Client secret')).toHaveValue('pending-secret');
    await waitFor(() => expect(useOnboarding.getState().env).not.toBeNull());
    expect(localStorage.getItem(DRAFT_KEY)).not.toMatch(/pending-|listener@example/);
    expect(JSON.stringify(sessionStorage)).not.toMatch(/pending-|listener@example/);
    click('Finish later');
    expect(JSON.stringify(useOnboarding.getState().draft)).not.toMatch(/pending-|listener@example/);
  });

  it('discards the pending Qobuz credentials after a successful sign-in', async () => {
    server.use(http.post('*/api/qobuz/auth/login', () => HttpResponse.json({ success: true })));
    const st = useOnboarding.getState();
    st.begin({ startAt: 'sources' });
    st.update((d) => {
      d.chain = ['qobuz'];
      d.qobuz = { email: 'listener@example.com', password: 'pending-password' };
    });
    const view = within(render(<Onboarding />).container);
    fireEvent.click(view.getByRole('button', { name: 'Sign in' }));
    await view.findByText('Signed in');
    expect(useOnboarding.getState().draft.qobuz).toBeUndefined();
  });

  it('a repeat open keeps the live API key, and so does a reopen in the same page (#2859)', () => {
    const st = useOnboarding.getState();
    st.begin({ startAt: 'sources' });
    st.update((d) => {
      d.slskd = { url: 'http://slskd:5030', apiKey: 'pending-key', connected: true };
    });
    st.next();
    st.begin({});
    st.back();
    expect(useOnboarding.getState().draft.slskd.apiKey).toBe('pending-key');
    st.update((d) => {
      d.qobuz = { email: 'me@example.com', password: 'pending-pw' };
    });
    st.close();
    st.begin({});
    expect(useOnboarding.getState().draft.slskd.apiKey).toBe('pending-key');
    expect(useOnboarding.getState().draft.qobuz).toEqual({
      email: 'me@example.com',
      password: 'pending-pw',
    });
    // storage still holds neither
    const raw = window.localStorage.getItem('soulsync:onboarding-draft') ?? '';
    expect(raw).not.toContain('pending-key');
    expect(raw).not.toContain('pending-pw');
  });

  it('keeps no secret, ever', () => {
    const d = emptyDraft();
    d.account.pin = '1234';
    d.account.password = 'pw';
    d.server.token = 'plex-token';
    d.slskd.apiKey = 'slskd-key';
    d.deezerArl = 'arl';
    d.spotify.clientSecret = 'sp';
    d.listenbrainz.token = 'lb';
    d.lastfm.apiKey = 'lf';
    d.video.tmdbKey = 'tmdb-secret';
    d.video.prowlarr.apiKey = 'pk';
    d.video.client.password = 'qb';
    d.video.client.apiKey = 'sab';
    const saved = JSON.stringify(stripSecrets(d));
    for (const secret of [
      '1234',
      '"pw"',
      'plex-token',
      'slskd-key',
      '"arl"',
      '"sp"',
      '"lb"',
      '"lf"',
      'tmdb-secret',
      '"pk"',
      '"qb"',
      '"sab"',
    ])
      expect(saved).not.toContain(secret);
  });

  it('a real session saves progress, the preview never does', () => {
    act(() => useOnboarding.getState().begin({ preview: true }));
    act(() => useOnboarding.getState().update((d) => void (d.account.name = 'Preview')));
    expect(localStorage.getItem(DRAFT_KEY)).toBeNull();

    act(() => useOnboarding.getState().begin({}));
    act(() => useOnboarding.getState().update((d) => void (d.account.name = 'Real')));
    act(() => useOnboarding.getState().go('server'));
    expect(JSON.parse(localStorage.getItem(DRAFT_KEY)!)).toMatchObject({
      step: 'server',
      draft: { account: { name: 'Real' } },
    });

    // "finish later" then coming back resumes where it stopped
    act(() => useOnboarding.getState().close());
    act(() => useOnboarding.getState().begin({}));
    expect(useOnboarding.getState().step).toBe('server');
    expect(useOnboarding.getState().draft.account.name).toBe('Real');
  });

  it('the preview starts clean even with a saved real draft', () => {
    act(() => useOnboarding.getState().begin({}));
    act(() => useOnboarding.getState().update((d) => void (d.account.name = 'Real')));
    act(() => useOnboarding.getState().begin({ preview: true }));
    expect(useOnboarding.getState().draft.account.name).toBe('');
    expect(useOnboarding.getState().step).toBe('welcome');
  });

  it('a preview started on movies and tv turns that step on', () => {
    act(() => useOnboarding.getState().begin({ preview: true, startAt: 'video' }));
    expect(useOnboarding.getState().draft.purposes).toContain('video');
  });

  it('back and next skip steps the purposes rule out', () => {
    const d = emptyDraft();
    d.purposes = ['video'];
    expect(neighbours('folders', d)).toEqual({ prev: 'server', next: 'video' });
    expect(neighbours('video', d)).toEqual({ prev: 'folders', next: 'ready' });
  });
});

describe('the shell handshake', () => {
  it('closing a real session hands control back to init.js once, the preview never does', () => {
    mountOnboardingHost();
    const done = vi.fn();
    window._onSetupWizardComplete = done;

    act(() => window.openSetupWizard?.({ preview: true }));
    act(() => window.closeSetupWizard?.());
    expect(done).not.toHaveBeenCalled();

    act(() => window.openSetupWizard?.());
    act(() => window.closeSetupWizard?.());
    act(() => window.closeSetupWizard?.());
    expect(done).toHaveBeenCalledTimes(1);
  });

  it('the developer preview button opens a preview at the chosen step', () => {
    const root = document.createElement('div');
    root.innerHTML = `
      <select id="ob-preview-step"><option value="sources" selected>x</option></select>
      <select id="ob-preview-env"><option value="bare" selected>x</option></select>
      <button id="ob-preview-open"></button>`;
    wireSetupPreviewControls(root);
    wireSetupPreviewControls(root);
    act(() => root.querySelector<HTMLButtonElement>('#ob-preview-open')!.click());
    const st = useOnboarding.getState();
    expect(st).toMatchObject({ open: true, preview: true, step: 'sources', pretend: 'bare' });
  });
});

describe('the ready screen', () => {
  function stubChecks() {
    server.use(
      http.post('*/api/onboarding/check-paths', () => HttpResponse.json({ results: {} })),
      http.post('*/api/onboarding/probe', () => HttpResponse.json({ ok: true, message: 'ok' })),
      http.get('*/api/discover/build-playlist/search-artists', () =>
        HttpResponse.json({ artists: [] }),
      ),
    );
  }

  function openAtReady(preview: boolean) {
    act(() => useOnboarding.getState().begin({ preview, startAt: 'ready' }));
    act(() =>
      useOnboarding.getState().update((d) => {
        d.account.name = 'Boulder';
        d.account.lock = 'open';
        d.server.kind = 'soulsync';
        d.playlistUrl = 'https://open.spotify.com/playlist/37i9dQZF1DXcBWIGoYBM5M';
      }),
    );
  }

  it('a failed save offers a retry, never Open SoulSync', async () => {
    stubChecks();
    const complete = vi.fn();
    server.use(
      http.post('*/api/settings', () =>
        HttpResponse.json({ success: false, error: 'Disk full' }, { status: 500 }),
      ),
      http.post('*/api/setup/complete', () => {
        complete();
        return HttpResponse.json({ success: true });
      }),
    );
    openAtReady(false);
    const screen = within(render(<ReadyStep onFinished={() => undefined} />).container);
    expect(await screen.findByText('Not saved yet')).toBeInTheDocument();
    expect(screen.getByText('Disk full')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: /Open SoulSync/ })).toBeNull();
    expect(screen.getByRole('button', { name: 'Try again' })).toBeInTheDocument();
    expect(complete).not.toHaveBeenCalled();
  });

  it('a refused completion keeps the screen up with the reason', async () => {
    server.use(http.all('*/api/*', () => HttpResponse.json({ success: true })));
    stubChecks();
    server.use(
      http.post('*/api/setup/complete', () =>
        HttpResponse.json({ success: false, error: 'Try again' }, { status: 503 }),
      ),
    );
    openAtReady(false);
    const finished = vi.fn();
    const screen = within(render(<ReadyStep onFinished={finished} />).container);
    const open = await screen.findByRole('button', { name: /Open SoulSync/ });
    await waitFor(() => expect(open).toBeEnabled());
    fireEvent.click(open);
    expect(await screen.findByRole('alert')).toHaveTextContent('Try again');
    expect(finished).not.toHaveBeenCalled();
    expect(takeSetupPlaylistLink()).toBeNull();
  });

  it('the preview closes without completing anything', async () => {
    const writes = vi.fn();
    server.use(
      http.all('*/api/*', ({ request }) => {
        // reads (environment, discovery, checks) are fine in a preview
        const path = new URL(request.url).pathname;
        if (!path.startsWith('/api/onboarding/')) writes(path);
        return HttpResponse.json({ success: true, found: {}, folders: {} });
      }),
    );
    stubChecks();
    openAtReady(true);
    const finished = vi.fn();
    const screen = within(render(<ReadyStep onFinished={finished} />).container);
    const close = await screen.findByRole('button', { name: /Close preview/ });
    await waitFor(() => expect(close).toBeEnabled());
    fireEvent.click(close);
    await waitFor(() => expect(finished).toHaveBeenCalled());
    expect(writes).not.toHaveBeenCalled();
    expect(takeSetupPlaylistLink()).toBeNull();
  });
});

it('checklist links to a docker-side address point at this host instead', () => {
  expect(browserHref('http://host.docker.internal:5030/shares')).toBe(
    `http://${window.location.hostname}:5030/shares`,
  );
  expect(browserHref('http://slskd.lan:5030/shares')).toBe('http://slskd.lan:5030/shares');
  expect(browserHref('http://metasync:8790')).toBe(`http://${window.location.hostname}:8790/`);
});

it('the checklist asks again when the tab comes back, so a share made in slskd ticks on return', async () => {
  let shared = false;
  let calls = 0;
  server.use(
    http.get('*/api/onboarding/checklist', () => {
      calls += 1;
      return HttpResponse.json({
        dismissed: false,
        items: [
          {
            id: 'slskd_shares',
            title: 'Share some music in slskd',
            description: '',
            action: 'Open slskd',
            done: shared,
          },
          {
            id: 'spotify',
            title: 'Connect Spotify',
            description: '',
            action: 'Connect',
            done: false,
          },
        ],
      });
    }),
  );
  const view = within(render(<FinishSetupCard />).container);
  expect(
    await view.findByRole('button', { name: 'Mark Share some music in slskd done' }),
  ).toBeInTheDocument();
  shared = true;
  act(() => document.dispatchEvent(new Event('visibilitychange')));
  expect(
    await view.findByRole('button', { name: 'Share some music in slskd, done' }),
  ).toBeInTheDocument();
  expect(calls).toBe(2);
});

it('an answer without a list shows no card and breaks nothing', async () => {
  let asked = false;
  server.use(
    http.get('*/api/onboarding/checklist', () => {
      asked = true;
      return HttpResponse.json({});
    }),
  );
  const { container } = render(<FinishSetupCard />);
  await vi.waitFor(() => expect(asked).toBe(true));
  await act(async () => void (await new Promise((r) => setTimeout(r, 0))));
  expect(container).toBeEmptyDOMElement();
});

it('offers MetaSync once it answers next door, and does not look again within the hour', async () => {
  window.localStorage.removeItem('soulsync-metasync-looked');
  let asked: unknown[] = [];
  let seen = false;
  server.use(
    http.get('*/api/onboarding/checklist', () =>
      HttpResponse.json({
        dismissed: false,
        items: [
          {
            id: 'spotify',
            title: 'Connect Spotify',
            description: '',
            action: 'Connect',
            done: false,
          },
          ...(seen
            ? [
                {
                  id: 'metasync',
                  title: 'Connect MetaSync',
                  description: '',
                  action: 'Connect',
                  done: false,
                },
              ]
            : []),
        ],
      }),
    ),
    http.post('*/api/onboarding/discover', async ({ request }) => {
      asked = [...asked, await request.json()];
      seen = true;
      return HttpResponse.json({ found: { metasync: 'http://metasync:8790' } });
    }),
  );
  const first = render(<FinishSetupCard />);
  expect(
    await within(first.container).findByRole('button', { name: 'Mark Connect MetaSync done' }),
  ).toBeInTheDocument();
  expect(asked).toEqual([{ services: ['metasync'], remember: true }]);
  first.unmount();
  seen = false;
  const second = render(<FinishSetupCard />);
  await within(second.container).findByRole('button', { name: 'Mark Connect Spotify done' });
  expect(asked).toHaveLength(1);
});
