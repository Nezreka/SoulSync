/**
 * #2859: going back in the setup flow must keep every secret typed so far,
 * in memory, for as long as the flow is open (the saved copy keeps none).
 */

import { act, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import { mountOnboardingHost } from './host';
import { emptyDraft } from './plan';
import { forgetSavedDraft, keepSecrets, stripSecrets, useOnboarding } from './store';

beforeEach(() => {
  server.use(
    http.get('*/api/onboarding/environment', () =>
      HttpResponse.json({ docker: false, platform: 'linux', folders: {} }),
    ),
    http.post('*/api/onboarding/discover', () => HttpResponse.json({ found: {} })),
    http.post('*/api/onboarding/check-paths', () => HttpResponse.json({ results: {} })),
    http.post('*/api/onboarding/probe', () => HttpResponse.json({ ok: true, message: 'ok' })),
    http.post('*/api/settings', () => HttpResponse.json({ success: true })),
    http.get('*/api/discover/build-playlist/search-artists', () =>
      HttpResponse.json({ artists: [] }),
    ),
  );
  localStorage.clear();
  mountOnboardingHost();
  act(() => useOnboarding.getState().close());
});

afterEach(() => {
  act(() => useOnboarding.getState().close());
});

describe('going back', () => {
  it('keeps the secrets typed on every step, through the ready screen and back', async () => {
    act(() => useOnboarding.getState().begin({}));
    act(() =>
      useOnboarding.getState().update((d) => {
        d.purposes = ['music', 'video'];
        d.slskd.url = 'http://slskd:5030';
        d.slskd.apiKey = 'slskd-key';
        d.spotify.clientId = 'sp-id';
        d.spotify.clientSecret = 'sp-secret';
        d.video.tmdbKey = 'tmdb-key';
        d.video.prowlarr.apiKey = 'prowlarr-key';
      }),
    );
    for (const step of [
      'sources',
      'metadata',
      'video',
      'ready',
      'video',
      'metadata',
      'sources',
    ] as const) {
      act(() => useOnboarding.getState().go(step));
      await waitFor(() => expect(useOnboarding.getState().step).toBe(step));
    }
    const d = useOnboarding.getState().draft;
    expect([
      d.slskd.apiKey,
      d.spotify.clientSecret,
      d.video.tmdbKey,
      d.video.prowlarr.apiKey,
    ]).toEqual(['slskd-key', 'sp-secret', 'tmdb-key', 'prowlarr-key']);
  });

  it('closing the flow and opening it again keeps them too', () => {
    act(() => useOnboarding.getState().begin({}));
    act(() =>
      useOnboarding.getState().update((d) => {
        d.account.name = 'Boulder';
        d.slskd.apiKey = 'slskd-key';
        d.video.tmdbKey = 'tmdb-key';
        d.games.igdbClientSecret = 'igdb-secret';
      }),
    );
    act(() => useOnboarding.getState().close());
    act(() => useOnboarding.getState().begin({}));
    const d = useOnboarding.getState().draft;
    expect([d.account.name, d.slskd.apiKey, d.video.tmdbKey, d.games.igdbClientSecret]).toEqual([
      'Boulder',
      'slskd-key',
      'tmdb-key',
      'igdb-secret',
    ]);
    // and the saved copy still has none
    expect(localStorage.getItem('soulsync:onboarding-draft')).not.toContain('slskd-key');
  });

  it('a finished setup forgets them', () => {
    act(() => useOnboarding.getState().begin({}));
    act(() => useOnboarding.getState().update((d) => void (d.slskd.apiKey = 'slskd-key')));
    act(() => useOnboarding.getState().close());
    forgetSavedDraft();
    act(() => useOnboarding.getState().begin({}));
    expect(useOnboarding.getState().draft.slskd.apiKey).toBe('');
  });

  it('a preview never hands its secrets to the real flow', () => {
    act(() => useOnboarding.getState().begin({}));
    act(() => useOnboarding.getState().update((d) => void (d.slskd.url = 'http://slskd:5030')));
    act(() => useOnboarding.getState().begin({ preview: true }));
    act(() => useOnboarding.getState().update((d) => void (d.slskd.apiKey = 'preview-key')));
    act(() => useOnboarding.getState().begin({}));
    expect(useOnboarding.getState().draft.slskd.apiKey).toBe('');
  });
});

describe('keepSecrets', () => {
  it('lays only the blanked fields back, never over a change the saved copy has', () => {
    const live = emptyDraft();
    live.slskd.url = 'http://old:5030';
    live.slskd.apiKey = 'key';
    live.spotify.clientSecret = 'sp';
    const saved = stripSecrets(live);
    saved.slskd.url = 'http://new:5030';
    const out = keepSecrets(saved, live);
    expect([out.slskd.url, out.slskd.apiKey, out.spotify.clientSecret]).toEqual([
      'http://new:5030',
      'key',
      'sp',
    ]);
    expect(keepSecrets(saved, null)).toBe(saved);
  });
});
