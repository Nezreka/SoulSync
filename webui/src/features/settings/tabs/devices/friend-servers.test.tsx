import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import type { FriendServer, FriendServers } from './friend-servers.api';

import { friendLine, FriendServersSection } from './friend-servers';
import { groupFingerprint } from './server-fingerprint';

const ALEX: FriendServer = {
  id: 3,
  name: "Alex's place",
  fingerprint: 'ee767f6e8f86',
  state: 'linked',
  online: true,
  last_seen: 1_800_000_000,
  linked_at: 1_800_000_000,
  we_reach: true,
  they_reach: false,
};

let list: FriendServers;
let calls: string[];
let answers: Record<string, [number, unknown]>;

beforeEach(() => {
  list = { available: true, fingerprint: 'aaaabbbbcccc', friends: [], codes: [] };
  calls = [];
  answers = {};
  vi.stubGlobal(
    'fetch',
    vi.fn(async (url: string, init?: RequestInit) => {
      const key = `${init?.method ?? 'GET'} ${String(url).replace(/^.*\/api\/friend-servers/, '')}`;
      calls.push(`${key}${typeof init?.body === 'string' ? ` ${init.body}` : ''}`);
      const [status, body] = answers[key] ?? [200, { success: true, ...list }];
      return new Response(JSON.stringify(body), { status });
    }),
  );
  Object.assign(window, { showToast: vi.fn(), showConfirmDialog: vi.fn(async () => true) });
});

afterEach(() => vi.unstubAllGlobals());

const draw = () => render(<FriendServersSection opened={1} active />);

describe('friend servers', () => {
  it('draws nothing until the service offers links', async () => {
    list.available = false;
    const { container } = draw();
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(container).toBeEmptyDOMElement();
  });

  it('keeps showing links that exist, without offering new ones', async () => {
    list.available = false;
    list.friends = [ALEX];
    draw();
    expect(await screen.findByText(/Alex's place/)).toBeInTheDocument();
    expect(screen.queryByText('Make a code')).toBeNull();
    expect(screen.getByText('Unlink')).toBeInTheDocument();
  });

  it('shows the code and the fingerprint to compare', async () => {
    answers['POST /codes'] = [
      201,
      {
        success: true,
        id: 9,
        code: 'ABCD-EFGH-JKMN-PQRS',
        seconds_left: 600,
        fingerprint: 'aaaabbbbcccc',
      },
    ];
    draw();
    fireEvent.click(await screen.findByText('Make a code'));
    expect(await screen.findByTestId('friend-code')).toHaveTextContent('ABCD-EFGH-JKMN-PQRS');
    expect(screen.getByText(groupFingerprint('aaaabbbbcccc'))).toBeInTheDocument();
  });

  it('finds first, links only after the fingerprint is confirmed', async () => {
    answers['POST /find'] = [
      200,
      { success: true, find_id: 'f1', fingerprint: 'ee767f6e8f86', already: false, name: null },
    ];
    answers['POST /link'] = [201, { success: true, friend: ALEX }];
    draw();
    fireEvent.click(await screen.findByText('I have a code'));
    fireEvent.change(screen.getByLabelText('Friend code'), { target: { value: ' abcd-efgh ' } });
    fireEvent.click(screen.getByText('Find'));
    expect(await screen.findByTestId('found-fingerprint')).toHaveTextContent(
      groupFingerprint('ee767f6e8f86'),
    );
    expect(calls.some((c) => c.startsWith('POST /link'))).toBe(false);
    fireEvent.click(screen.getByText('It matches, link them'));
    await waitFor(() => expect(calls).toContain('POST /link {"find_id":"f1"}'));
    expect(calls).toContain('POST /find {"code":"abcd-efgh"}');
  });

  it('says why a code did not work', async () => {
    answers['POST /find'] = [404, { success: false, error: "That code didn't work." }];
    draw();
    fireEvent.click(await screen.findByText('I have a code'));
    fireEvent.change(screen.getByLabelText('Friend code'), { target: { value: 'x' } });
    fireEvent.click(screen.getByText('Find'));
    expect(await screen.findByText("That code didn't work.")).toBeInTheDocument();
  });

  it('asks before unlinking, not before clearing an ended link', async () => {
    list.friends = [ALEX, { ...ALEX, id: 4, name: 'Old', state: 'ended', online: false }];
    draw();
    fireEvent.click(await screen.findByText('Remove'));
    await waitFor(() => expect(calls).toContain('DELETE /4'));
    const ask = (window as unknown as { showConfirmDialog: ReturnType<typeof vi.fn> })
      .showConfirmDialog;
    expect(ask).not.toHaveBeenCalled();
    ask.mockResolvedValueOnce(false);
    fireEvent.click(screen.getByText('Unlink'));
    await waitFor(() => expect(ask).toHaveBeenCalled());
    expect(calls).not.toContain('DELETE /3');
  });

  it('says how a friend is doing', () => {
    const now = 1_800_000_000_000 + 3 * 3600 * 1000;
    expect(friendLine({ ...ALEX, online: false }, now)).toContain('3 hours ago');
    expect(friendLine({ ...ALEX, online: false, last_seen: null })).toContain('Not seen yet');
    expect(friendLine(ALEX)).toContain('Nothing is shared yet');
  });
});
