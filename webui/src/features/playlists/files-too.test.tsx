/** the files a playlist downloaded, in its delete dialog */

import { act, fireEvent, render, screen } from '@testing-library/react';
import { useState } from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { FilesPreview } from './files-too';

import { FilesToo, filesText, staysText, useFilesPreview } from './files-too';

const LOOK: FilesPreview = {
  allowed: true,
  songs: 43,
  bytes: 1610612736,
  kept: 12,
  reasons: { liked: 3, other_playlist: 8, library: 1 },
  checking: false,
  token: 'tok',
};

describe('what it says', () => {
  it('names why songs stay, the same order every time', () => {
    expect(staysText(LOOK)).toBe(
      '12 songs stay: 8 in another playlist, 3 liked or rated, 1 also added another way.',
    );
    expect(staysText({ ...LOOK, kept: 1, reasons: { unsure: 1 } })).toBe(
      '1 song stays: 1 maybe not from this playlist.',
    );
    expect(staysText({ ...LOOK, kept: 2, reasons: { busy: 2 } })).toBe(
      '2 songs stay: 2 on a wishlist or downloading.',
    );
    expect(staysText({ ...LOOK, kept: 0, reasons: {} })).toBe('');
  });

  it("says so when the media server couldn't be asked", () => {
    expect(
      staysText({ ...LOOK, songs: 0, kept: 5, reasons: { likes_unknown: 4, unsure: 1 } }),
    ).toBe("Your media server couldn't say which songs people like, so the files stay.");
  });

  it('says what a delete did', () => {
    const done = { deleted: 43, bytes: 1610612736, failed: 0, running: false };
    expect(filesText(undefined)).toBe('');
    expect(filesText(done)).toBe('43 songs deleted too, 1.5 GB.');
    expect(filesText({ ...done, deleted: 1, failed: 2 })).toBe(
      "1 song deleted too, 1.5 GB. 2 songs couldn't be deleted.",
    );
    expect(filesText({ ...done, deleted: 0, failed: 1 })).toBe("1 song couldn't be deleted.");
    expect(filesText({ ...done, deleted: 0 })).toBe(
      'The files stayed: something else wants them now.',
    );
    expect(filesText({ ...done, running: true })).toBe(
      "The files are still being deleted. You'll hear when that's done.",
    );
  });
});

const asked: unknown[] = [];
let answers: { status?: number; body: unknown }[] = [];
beforeEach(() => {
  vi.useFakeTimers();
  asked.length = 0;
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      asked.push({ url, body: JSON.parse(String(init?.body)) });
      const next = answers.length > 1 ? answers.shift()! : answers[0];
      return new Response(JSON.stringify(next.body), { status: next.status ?? 200 });
    }),
  );
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

function Dialog({ ask = true }: { ask?: boolean }) {
  const [on, setOn] = useState(false);
  const preview = useFilesPreview([3, 4], ask);
  return (
    <>
      <FilesToo preview={preview} on={on} onChange={setOn} />
      <em>{on ? 'with files' : 'without'}</em>
    </>
  );
}
const settle = () => act(async () => void (await vi.advanceTimersByTimeAsync(0)));

describe('the choice', () => {
  it('is off until ticked, and says how many and how much first', async () => {
    answers = [{ body: { success: true, ...LOOK } }];
    render(<Dialog />);
    expect(screen.queryByRole('checkbox')).toBeNull();
    await settle();
    expect(asked).toEqual([
      { url: '/api/mirrored-playlists/delete-preview', body: { ids: [3, 4] } },
    ]);
    const box = screen.getByRole<HTMLInputElement>('checkbox');
    expect(box.checked).toBe(false);
    expect(screen.getByText('without')).toBeInTheDocument();
    expect(screen.getByText('Also delete the 43 songs it downloaded')).toBeInTheDocument();
    expect(screen.getByText(/^1\.5 GB\./)).toBeInTheDocument();
    expect(screen.getByText(/^12 songs stay/)).toBeInTheDocument();
    fireEvent.click(box);
    expect(screen.getByText('with files')).toBeInTheDocument();
  });

  it('waits for the media server and asks again', async () => {
    answers = [
      { body: { success: true, ...LOOK, songs: 0, kept: 0, reasons: {}, checking: true } },
      { body: { success: true, ...LOOK } },
    ];
    render(<Dialog />);
    await settle();
    expect(screen.getByRole('status')).toHaveTextContent('Looking for files nothing else needs…');
    expect(screen.queryByRole('checkbox')).toBeNull();
    await act(async () => void (await vi.advanceTimersByTimeAsync(1500)));
    expect(screen.getByRole('checkbox')).toBeInTheDocument();
    expect(asked).toHaveLength(2);
  });

  it('only says why when none of them can go', async () => {
    answers = [{ body: { success: true, ...LOOK, songs: 0, token: null } }];
    render(<Dialog />);
    await settle();
    expect(screen.queryByRole('checkbox')).toBeNull();
    expect(screen.getByText(/^12 songs stay/)).toBeInTheDocument();
  });

  it.each([
    ['somebody who may not', { body: { success: true, allowed: false } }],
    ['an older server', { status: 404, body: { error: 'nope' } }],
    [
      'a playlist that downloaded nothing',
      { body: { success: true, ...LOOK, songs: 0, kept: 0, reasons: {} } },
    ],
  ])('shows nothing for %s', async (_who, answer) => {
    answers = [answer];
    const { container } = render(<Dialog />);
    await settle();
    expect(container.querySelector('p, label')).toBeNull();
  });

  it("asks nothing when it shouldn't, and stops when it closes", async () => {
    answers = [{ body: { success: true, ...LOOK, checking: true } }];
    render(<Dialog ask={false} />).unmount();
    expect(asked).toHaveLength(0);
    const open = render(<Dialog />);
    await settle();
    open.unmount();
    await vi.advanceTimersByTimeAsync(10_000);
    expect(asked).toHaveLength(1);
  });
});
