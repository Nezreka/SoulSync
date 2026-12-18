/**
 * #2847: a video settings save reads the server's answer. A refused save puts
 * the control back, says why, and never says "saved"; the Save button's
 * savers say so too.
 */

import { act, fireEvent, render, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { MonitorSpecialsRow, VideoPagesCard } from './library-video-prefs';
import { videoDownloads } from './video-downloads';
import { videoPrefs } from './video-prefs';
import { postSettings, sendSettings } from './video-save';

type Shell = Window & Record<string, unknown>;
const shell = window as unknown as Shell;
let toast: ReturnType<typeof vi.fn<(message: string, type?: string) => void>>;
/** what each POST gets: a status and a body, or 'throw' for no answer */
let postAnswer: { status: number; body: unknown } | 'throw';

beforeEach(() => {
  videoPrefs.reset();
  videoDownloads.reset();
  postAnswer = { status: 200, body: { status: 'saved' } };
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      if ((init?.method || 'GET') === 'GET') {
        const data =
          url === '/api/video/downloads/config'
            ? { monitor_specials: true, redownload_failed: true, movies_path: '/m' }
            : { billboard_autoplay: false, watch_region: 'US' };
        return Promise.resolve({
          ok: true,
          status: 200,
          json: () => Promise.resolve(data),
        } as Response);
      }
      if (postAnswer === 'throw') return Promise.reject(new TypeError('Failed to fetch'));
      const { status, body } = postAnswer;
      return Promise.resolve({
        ok: status >= 200 && status < 300,
        status,
        json: () =>
          body === undefined ? Promise.reject(new SyntaxError('no json')) : Promise.resolve(body),
      } as Response);
    }),
  );
  toast = vi.fn<(message: string, type?: string) => void>();
  shell.showToast = toast;
});

afterEach(() => {
  vi.unstubAllGlobals();
  delete shell.showToast;
});

const toasts = (type: string) =>
  toast.mock.calls.filter((c) => c[1] === type).map((c) => c[0] as string);

describe('sendSettings', () => {
  it('a 200 saved', async () => {
    expect(await postSettings('/x', {})).toBeNull();
  });

  it("the server's own error, else its status, else no answer", async () => {
    postAnswer = { status: 400, body: { error: 'extra folders must be a list' } };
    expect(await postSettings('/x', {})).toBe('extra folders must be a list');
    postAnswer = { status: 500, body: undefined };
    expect(await postSettings('/x', {})).toBe('the server answered 500');
    postAnswer = 'throw';
    expect(await postSettings('/x', {})).toBe("the server didn't answer");
  });

  it('a 200 that says it failed is a failure', async () => {
    postAnswer = { status: 200, body: { success: false, error: 'locked' } };
    expect(await sendSettings('/x', {})).toEqual({ error: 'locked', data: null });
  });
});

describe('the video downloads config', () => {
  it.each([
    ['a 500', { status: 500, body: undefined }],
    ['no answer', 'throw'],
  ] as const)('a switch put back after %s, and the reason shown', async (_name, answer) => {
    await videoDownloads.load();
    postAnswer = answer as typeof postAnswer;
    const ok = await videoDownloads.change({ redownload_failed: false });
    expect(ok).toBe(false);
    // the store holds what the server has, not the lost value
    expect(videoDownloads.get().config?.redownload_failed).toBe(true);
    expect(toasts('error')[0]).toMatch(/^Couldn't save the video settings: /);
  });

  it('a save that lands keeps the value, and a later refused one goes back to it', async () => {
    await videoDownloads.load();
    expect(await videoDownloads.change({ redownload_failed: false })).toBe(true);
    postAnswer = { status: 500, body: undefined };
    videoDownloads.edit({ movies_path: '/typed-but-lost' });
    expect(await videoDownloads.save()).toBe(false);
    expect(videoDownloads.get().config?.redownload_failed).toBe(false);
    // nothing unsaved stays behind to ride along with the next save
    expect(videoDownloads.get().config?.movies_path).toBe('/m');
  });
});

describe('Monitor Specials', () => {
  it('a refused save puts the switch back and never says it worked', async () => {
    await videoDownloads.load();
    render(<MonitorSpecialsRow />);
    const box = document.getElementById('video-monitor-specials') as HTMLInputElement;
    expect(box.checked).toBe(true);
    postAnswer = { status: 500, body: { error: 'database is locked' } };
    await act(async () => {
      fireEvent.click(box);
    });
    await waitFor(() => expect(box.checked).toBe(true));
    expect(toasts('success')).toEqual([]);
    expect(toasts('error')).toEqual(["Couldn't save Monitor Specials: database is locked"]);
  });
});

describe('Video pages', () => {
  it('a refused save says why, puts autoplay back, and never says "Preferences saved"', async () => {
    await videoPrefs.load();
    render(<VideoPagesCard />);
    const box = document.getElementById('video-billboard-autoplay') as HTMLInputElement;
    postAnswer = { status: 500, body: undefined };
    await act(async () => {
      fireEvent.click(box);
    });
    await waitFor(() => expect(box.checked).toBe(false));
    expect(toasts('success')).toEqual([]);
    expect(toasts('error')).toEqual(["Couldn't save your preferences: the server answered 500"]);
  });

  it('a save that lands says so', async () => {
    await videoPrefs.load();
    render(<VideoPagesCard />);
    await act(async () => {
      fireEvent.click(document.getElementById('video-billboard-autoplay') as HTMLInputElement);
    });
    await waitFor(() => expect(toasts('success')).toEqual(['Preferences saved']));
  });
});
