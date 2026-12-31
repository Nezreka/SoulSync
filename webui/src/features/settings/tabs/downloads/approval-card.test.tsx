/**
 * Downloads > Policies: "When you approve a request" (#2199). The Requests
 * page's approval settings on each media's own scope, reachable from either
 * side with nothing waiting: Music and Audiobooks save with the page, Video
 * at once, and only an admin sees them.
 */

import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { createSettingsStore, type SettingsStore } from '../../settings-store';
import { videoDownloads } from '../video-downloads';
import { ApprovalCard } from './approval-card';
import { approvalModes } from './approval-modes';
import { PoliciesView } from './policies-view';

type Shell = Window & {
  _settingsAutosaveOff?: boolean;
  showToast?: (message: string, type: string) => void;
};
const shell = window as Shell;

const AUTO = { music: 'auto', movie: 'auto', tv: 'auto', anime: 'auto', audiobook: 'auto' };

let store: SettingsStore;
let answer: { status: number; body: unknown };
let saveAnswer: { status: number; body: unknown } | null;
let puts: unknown[];

function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

beforeEach(() => {
  approvalModes.reset();
  videoDownloads.reset();
  answer = { status: 200, body: { success: true, modes: AUTO, may_change: true } };
  saveAnswer = null;
  puts = [];
  shell.showToast = vi.fn();
  store = createSettingsStore({ post: () => Promise.resolve({ success: true }), delay: 0 });
  vi.stubGlobal(
    'fetch',
    vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const req = input instanceof Request ? input : null;
      const url = req ? req.url : input instanceof URL ? input.href : (input as string);
      const method = (req?.method || init?.method || 'GET').toUpperCase();
      if (url.includes('/api/requests/acquisition') && method === 'PUT') {
        const body = JSON.parse(req ? await req.clone().text() : (init?.body as string)) as {
          modes: Record<string, string>;
        };
        puts.push(body);
        if (saveAnswer) return json(saveAnswer.body, saveAnswer.status);
        return json({ success: true, modes: { ...AUTO, ...body.modes } });
      }
      if (url.includes('/api/requests/acquisition')) return json(answer.body, answer.status);
      return json({ success: true });
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete shell._settingsAutosaveOff;
  delete shell.showToast;
});

const card = (scope: string) => document.getElementById(`stg-approval-${scope}`);
const pressed = (name: string) => screen.getByRole('button', { name }).getAttribute('aria-pressed');

describe('which rows each scope holds', () => {
  it('Music holds Music, Video holds Movies and TV, Audiobooks holds Audiobooks, Shared none', async () => {
    render(<PoliciesView store={store} scope="music" onScopeChange={() => undefined} />);
    await waitFor(() => expect(card('music')).toBeTruthy());
    const rows = (scope: string) =>
      within(card(scope)!)
        .getAllByRole('button', { name: /: download automatically$/, hidden: true })
        .map((b) => b.getAttribute('aria-label')?.split(':')[0]);
    expect(rows('music')).toEqual(['Music']);
    expect(rows('video')).toEqual(['Movies', 'TV']);
    expect(rows('audiobooks')).toEqual(['Audiobooks']);
    // each card sits on its own scope's panel
    expect(card('music')!.closest('#stg-behaviour-music')).toBeTruthy();
    expect(card('video')!.closest('#stg-behaviour-video')).toBeTruthy();
    expect(card('audiobooks')!.closest('#stg-behaviour-audiobooks')).toBeTruthy();
    expect(document.querySelector('#stg-behaviour-shared [data-approval-scope]')).toBeNull();
    expect(card('music')!.textContent).toContain('When you approve a request');
  });

  it('shows no card to someone who may not change it', async () => {
    answer = { status: 200, body: { success: true, modes: AUTO, may_change: false } };
    render(<ApprovalCard store={store} scope="video" />);
    await act(() => approvalModes.load(0));
    expect(card('video')).toBeNull();
  });

  it('shows no card when the setting cannot be read', async () => {
    answer = { status: 500, body: { success: false, error: 'boom' } };
    render(<ApprovalCard store={store} scope="music" />);
    await act(() => approvalModes.load(0));
    expect(approvalModes.get().status).toBe('failed');
    expect(card('music')).toBeNull();
  });

  it('shows what the server holds', async () => {
    answer = {
      status: 200,
      body: { success: true, modes: { ...AUTO, tv: 'manual' }, may_change: true },
    };
    render(<ApprovalCard store={store} scope="video" />);
    await waitFor(() => expect(card('video')).toBeTruthy());
    expect(pressed('TV: I pick the release')).toBe('true');
    expect(pressed('Movies: download automatically')).toBe('true');
  });
});

describe('Music and Audiobooks save with the page', () => {
  it('saves a change with the autosave, one kind', async () => {
    render(<ApprovalCard store={store} scope="music" />);
    await waitFor(() => expect(card('music')).toBeTruthy());
    fireEvent.click(screen.getByRole('button', { name: 'Music: I pick the release' }));
    expect(pressed('Music: I pick the release')).toBe('true');
    await waitFor(() => expect(puts).toEqual([{ modes: { music: 'manual' } }]));
    await waitFor(() => expect(store.hasPending()).toBe(false));
    expect(approvalModes.get().modes?.music).toBe('manual');
  });

  it('waits for the Save button while autosave is off', async () => {
    shell._settingsAutosaveOff = true;
    render(<ApprovalCard store={store} scope="audiobooks" />);
    await waitFor(() => expect(card('audiobooks')).toBeTruthy());
    fireEvent.click(screen.getByRole('button', { name: 'Audiobooks: I pick the release' }));
    await act(() => new Promise((resolve) => setTimeout(resolve, 20)));
    expect(puts).toEqual([]);
    expect(store.hasPending()).toBe(true);
    expect(pressed('Audiobooks: I pick the release')).toBe('true');
    await act(async () => {
      expect(await store.flush()).toBe(true);
    });
    expect(puts).toEqual([{ modes: { audiobook: 'manual' } }]);
  });

  it('a change taken back before the save sends nothing', async () => {
    shell._settingsAutosaveOff = true;
    render(<ApprovalCard store={store} scope="music" />);
    await waitFor(() => expect(card('music')).toBeTruthy());
    fireEvent.click(screen.getByRole('button', { name: 'Music: I pick the release' }));
    fireEvent.click(screen.getByRole('button', { name: 'Music: download automatically' }));
    expect(store.hasPending()).toBe(false);
    expect(pressed('Music: download automatically')).toBe('true');
  });

  it('a save that fails stays waiting and is said in the save status', async () => {
    saveAnswer = { status: 500, body: { success: false, error: 'disk full' } };
    render(<ApprovalCard store={store} scope="music" />);
    await waitFor(() => expect(card('music')).toBeTruthy());
    fireEvent.click(screen.getByRole('button', { name: 'Music: I pick the release' }));
    await waitFor(() => expect(store.getState().error).toBeTruthy());
    expect(store.hasPending()).toBe(true);
    expect(pressed('Music: I pick the release')).toBe('true');
    expect(approvalModes.get().modes?.music).toBe('auto');
  });
});

describe('anime on the Video card', () => {
  it('shows anime with TV only while there is an anime side', async () => {
    answer = {
      status: 200,
      body: { success: true, modes: AUTO, may_change: true, anime_side: true },
    };
    render(<ApprovalCard store={store} scope="video" />);
    await waitFor(() => expect(card('video')).toBeTruthy());
    expect(
      within(card('video')!)
        .getAllByRole('button', { name: /: download automatically$/ })
        .map((b) => b.getAttribute('aria-label')?.split(':')[0]),
    ).toEqual(['Movies', 'TV', 'Anime']);
    expect(card('video')!.textContent).toContain(
      'What happens next for movie, TV and anime requests. Saves at once.',
    );
  });

  it('no anime side, no anime row', async () => {
    render(<ApprovalCard store={store} scope="video" />);
    await waitFor(() => expect(card('video')).toBeTruthy());
    expect(screen.queryByRole('button', { name: 'Anime: I pick the release' })).toBeNull();
    expect(card('video')!.textContent).toContain(
      'What happens next for movie and TV requests. Saves at once.',
    );
  });

  it('a TV click saves anime as it shows, an anime click only anime', async () => {
    answer = {
      status: 200,
      body: { success: true, modes: AUTO, may_change: true, anime_side: true },
    };
    render(<ApprovalCard store={store} scope="video" />);
    await waitFor(() => expect(card('video')).toBeTruthy());
    fireEvent.click(screen.getByRole('button', { name: 'TV: I pick the release' }));
    await waitFor(() => expect(puts).toEqual([{ modes: { tv: 'manual', anime: 'auto' } }]));
    await waitFor(() => expect(pressed('TV: I pick the release')).toBe('true'));
    expect(pressed('Anime: download automatically')).toBe('true');
    fireEvent.click(screen.getByRole('button', { name: 'Anime: I pick the release' }));
    await waitFor(() => expect(puts[1]).toEqual({ modes: { anime: 'manual' } }));
  });
});

describe('Video saves at once', () => {
  it('saves a click straight away, autosave or not', async () => {
    shell._settingsAutosaveOff = true;
    render(<ApprovalCard store={store} scope="video" />);
    await waitFor(() => expect(card('video')).toBeTruthy());
    fireEvent.click(screen.getByRole('button', { name: 'TV: I pick the release' }));
    await waitFor(() => expect(puts).toEqual([{ modes: { tv: 'manual' } }]));
    expect(store.hasPending()).toBe(false);
    await waitFor(() => expect(pressed('TV: I pick the release')).toBe('true'));
  });

  it('a save that fails puts the row back and says why', async () => {
    saveAnswer = {
      status: 403,
      body: { success: false, error: 'Only an admin changes how approved requests download.' },
    };
    render(<ApprovalCard store={store} scope="video" />);
    await waitFor(() => expect(card('video')).toBeTruthy());
    fireEvent.click(screen.getByRole('button', { name: 'Movies: I pick the release' }));
    await waitFor(() =>
      expect(shell.showToast).toHaveBeenCalledWith(
        'Only an admin changes how approved requests download.',
        'error',
      ),
    );
    expect(pressed('Movies: download automatically')).toBe('true');
    expect(approvalModes.get().modes?.movie).toBe('auto');
  });
});
