/**
 * #2763: a hardlink that couldn't be made is said on the setting's own row,
 * and Check hardlinks makes a real link and says what happened.
 */

import { act, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { HardlinkStatus } from './library-video-organization';
import { videoOrganization } from './video-organization';

let answers: Record<string, unknown>;
let posted: Array<Record<string, unknown> | undefined>;

beforeEach(() => {
  videoOrganization.resetState();
  posted = [];
  answers = {
    'GET /api/video/organization': { torrent_hardlinks: true },
    'GET /api/video/organization/hardlinks': {
      success: true,
      last: {
        ok: false,
        message:
          "Hardlinks aren't possible here: /downloads/complete and /library/Movies are on different mounts. Mount a common parent folder into the container.",
      },
    },
    'POST /api/video/organization/hardlinks/check': {
      success: true,
      ok: false,
      results: [
        {
          ok: false,
          message: "Hardlinks aren't possible here: /dl and /lib are on different mounts.",
        },
      ],
    },
  };
  vi.stubGlobal(
    'fetch',
    vi.fn((url: string, init?: RequestInit) => {
      const method = init?.method || 'GET';
      if (method === 'POST')
        posted.push(typeof init?.body === 'string' ? JSON.parse(init.body) : undefined);
      const data = answers[`${method} ${url}`] ?? { success: true };
      return Promise.resolve({ ok: true, json: () => Promise.resolve(data) } as Response);
    }),
  );
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function loaded() {
  await act(async () => {
    await videoOrganization.load();
  });
}

describe('hardlink status', () => {
  it('says why the last torrent was copied, once the settings loaded', async () => {
    render(<HardlinkStatus on />);
    expect(document.getElementById('vo-hardlinks-last')).toBeNull();
    await loaded();
    await waitFor(() =>
      expect(document.getElementById('vo-hardlinks-last')?.textContent).toContain(
        'Mount a common parent folder into the container.',
      ),
    );
  });

  it('says two names are one file when the last one linked', async () => {
    answers['GET /api/video/organization/hardlinks'] = { success: true, last: { ok: true } };
    render(<HardlinkStatus on />);
    await loaded();
    await waitFor(() =>
      expect(document.getElementById('vo-hardlinks-last')?.textContent).toContain(
        'same file under two names',
      ),
    );
  });

  it('runs a real check with the typed folder and shows each answer', async () => {
    render(<HardlinkStatus on />);
    await loaded();
    fireEvent.input(document.getElementById('vo-hardlinks-folder')!, {
      target: { value: ' /downloads/complete ' },
    });
    fireEvent.click(document.getElementById('vo-hardlinks-check')!);
    await waitFor(() =>
      expect(document.getElementById('vo-hardlinks-said')?.textContent).toContain(
        "Hardlinks aren't possible",
      ),
    );
    expect(posted).toEqual([{ download_dir: '/downloads/complete' }]);
    expect(screen.getByText(/\/dl and \/lib are on different mounts/)).toBeTruthy();
  });

  it('says nothing about the last torrent when hardlinks are off', async () => {
    render(<HardlinkStatus on={false} />);
    await loaded();
    await waitFor(() => expect(posted).toEqual([]));
    expect(document.getElementById('vo-hardlinks-last')).toBeNull();
  });
});
