import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { http, HttpResponse } from 'msw';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { server } from '@/test/msw';

import type { ChatMessage, Conversation, Conversations } from './-messages.api';

import { Messages } from './-messages';
import { newMessageId } from './-messages.api';

vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<object>()),
  Link: ({ to, children, activeOptions: _, ...rest }: Record<string, never>) => (
    <a href={to} {...(rest as object)}>
      {children}
    </a>
  ),
}));
const said: string[] = [];
vi.mock('../-ui/notice', () => ({ notify: (text: string) => said.push(text) }));

const NOW = Date.now() / 1000;
const msg = (n: number, text: string, more: Partial<ChatMessage> = {}): ChatMessage => ({
  id: `m${n}`,
  n,
  mine: false,
  kind: 'text',
  text,
  at: NOW - 100 + n,
  state: null,
  why_not: null,
  unread: false,
  ...more,
});
const OWL = {
  profile_id: 'p1',
  handle: 'owl',
  display_name: 'Owl',
  avatar_data_url: '',
  avatar_color: '#0090ff',
  can: 'yes' as const,
  why_not: null,
};
const ON = { state: 'on' as const, words: null, read_receipts: true, text_max: 4000 };

let list: Conversations;
let talk: Conversation;
let posts: { path: string; body: Record<string, unknown> }[];
let refuse: string | null;
let nextN: number;

beforeEach(() => {
  said.length = 0;
  posts = [];
  refuse = null;
  nextN = 100;
  talk = {
    ...ON,
    person: OWL,
    messages: [msg(1, 'hi'), msg(2, 'hello', { mine: true, state: 'delivered' })],
    more: false,
    safety_code: Array.from({ length: 12 }, (_, i) => String(10_000 + i)).join(' '),
    key_changed_at: null,
  };
  list = {
    ...ON,
    unread: 0,
    conversations: [{ ...OWL, unread: 0, last: talk.messages[1] }],
    friends: [OWL],
  };
  server.use(
    http.get('/api/social/overview', () => HttpResponse.json({ friends: [] })),
    http.get('/api/social/messages', () => HttpResponse.json(list)),
    http.get('/api/social/messages/with/:handle', ({ request }) => {
      const before = Number(new URL(request.url).searchParams.get('before')) || 0;
      return HttpResponse.json(
        before ? { ...talk, messages: [msg(0.5, 'long ago')], more: false } : talk,
      );
    }),
    http.post('/api/social/messages/:what', async ({ request, params }) => {
      const body = (await request.json()) as Record<string, unknown>;
      posts.push({ path: String(params.what), body });
      if (refuse) return HttpResponse.json({ error: refuse }, { status: 400 });
      if (params.what === 'send') {
        const message = msg(nextN++, String(body.text), {
          id: String(body.id),
          mine: true,
          state: 'sent',
          at: NOW,
        });
        talk = { ...talk, messages: [...talk.messages, message] };
        return HttpResponse.json({ message });
      }
      if (params.what === 'again') {
        const message = { ...talk.messages.at(-1)!, state: 'sent' as const, why_not: null };
        talk = { ...talk, messages: [...talk.messages.slice(0, -1), message] };
        return HttpResponse.json({ message });
      }
      if (params.what === 'read')
        talk = { ...talk, messages: talk.messages.map((m) => ({ ...m, unread: false })) };
      if (params.what === 'clear') {
        talk = { ...talk, messages: [] };
        return HttpResponse.json({ cleared: 2 });
      }
      if (params.what === 'settings') {
        list = { ...list, state: body.on === false ? 'off' : 'on', words: null };
        return HttpResponse.json(list);
      }
      return HttpResponse.json({ ok: true });
    }),
  );
});
afterEach(() => vi.restoreAllMocks());

const show = (handle?: string) => {
  const onProfile = vi.fn();
  render(
    <QueryClientProvider
      client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}
    >
      <Messages profileId={4} handle={handle} onProfile={onProfile} />
    </QueryClientProvider>,
  );
  return onProfile;
};
const sentTo = (what: string) => posts.filter((p) => p.path === what);
const box = () => screen.findByRole('textbox', { name: 'Your message' });

describe('who you write with', () => {
  it('each conversation with its last line, its address and what is unread', async () => {
    list.conversations[0] = { ...OWL, unread: 3, last: msg(9, 'are you there') };
    list.unread = 3;
    const heard = vi.fn();
    window.addEventListener('ss:social-unread', heard);
    show();
    const row = await screen.findByRole('link', { name: /Owl/ });
    expect(row).toHaveAttribute('href', '/player/social/messages/owl');
    expect(row).toHaveTextContent('are you there');
    expect(within(row).getByLabelText('3 unread')).toBeInTheDocument();
    expect((heard.mock.calls[0][0] as CustomEvent).detail).toBe(3);
    window.removeEventListener('ss:social-unread', heard);
  });

  it('before the first word, your friends stand there', async () => {
    list.conversations = [];
    list.friends = [
      OWL,
      {
        ...OWL,
        profile_id: 'p2',
        handle: 'cat',
        display_name: 'Cat',
        can: 'off',
        why_not: 'They have not turned on messaging yet.',
      },
    ];
    show();
    expect(await screen.findByRole('link', { name: /Owl/ })).toBeInTheDocument();
    expect(screen.getByRole('link', { name: /Cat/ })).toHaveTextContent('They have not turned on');
  });

  it.each([
    ['off', 'Turn on messages'],
    ['no_profile', 'Your profile'],
  ] as const)('%s: one thing to do', async (state, button) => {
    list = { ...list, state, words: 'Why.', conversations: [], friends: [] };
    const onProfile = show();
    fireEvent.click(await screen.findByRole('button', { name: button }));
    if (state === 'off')
      await waitFor(() => expect(sentTo('settings')[0]?.body).toEqual({ on: true }));
    else expect(onProfile).toHaveBeenCalled();
  });

  it('turned off, what is there stays readable', async () => {
    list = { ...list, state: 'off', words: 'Messages are off.' };
    show();
    expect(await screen.findByRole('link', { name: /Owl/ })).toBeInTheDocument();
    expect(screen.getByRole('status')).toHaveTextContent('Messages are off.');
    expect(screen.queryByRole('button', { name: 'Write to a friend' })).toBeNull();
  });

  it('the settings: on, receipts, and a new key only after asking', async () => {
    show();
    fireEvent.click(await screen.findByRole('button', { name: 'Message settings' }));
    fireEvent.click(screen.getByRole('switch', { name: "Say when you've read something" }));
    await waitFor(() => expect(sentTo('settings')[0]?.body).toEqual({ read_receipts: false }));
    await waitFor(() => expect(screen.getByRole('button', { name: 'New key' })).toBeEnabled());
    fireEvent.click(screen.getByRole('button', { name: 'New key' }));
    expect(sentTo('settings')).toHaveLength(1);
    const ask = screen.getByRole('dialog', { name: 'Make a new key?' });
    fireEvent.click(within(ask).getByRole('button', { name: 'New key' }));
    await waitFor(() => expect(sentTo('settings')[1]?.body).toEqual({ new_key: true }));
  });
});

describe('a conversation', () => {
  it('goes out, stands there at once and says how far it got', async () => {
    show('owl');
    const write = await box();
    fireEvent.change(write, { target: { value: ' see you at 8 ' } });
    fireEvent.keyDown(write, { key: 'Enter' });
    expect(write).toHaveValue('');
    expect(within(screen.getByRole('log')).getByText('see you at 8')).toBeInTheDocument();
    await waitFor(() => expect(sentTo('send')).toHaveLength(1));
    expect(sentTo('send')[0].body).toMatchObject({ handle: 'owl', text: 'see you at 8' });
    expect(sentTo('send')[0].body.id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4/);
    expect(await screen.findByText(/^Sent/)).toBeInTheDocument();
    expect(screen.getAllByText('see you at 8')).toHaveLength(1);
  });

  it('shift and enter is a new line, and so is an enter that picks a word', async () => {
    show('owl');
    const write = await box();
    fireEvent.change(write, { target: { value: 'a' } });
    fireEvent.keyDown(write, { key: 'Enter', shiftKey: true });
    fireEvent.keyDown(write, { key: 'Enter', isComposing: true });
    expect(write).toHaveValue('a');
    expect(sentTo('send')).toHaveLength(0);
  });

  it('refused: what you wrote is back in the box, with the reason', async () => {
    refuse = 'You are no longer friends.';
    show('owl');
    const write = await box();
    fireEvent.change(write, { target: { value: 'hello?' } });
    fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    await waitFor(() => expect(said).toEqual(['You are no longer friends.']));
    expect(write).toHaveValue('hello?');
  });

  it("no answer isn't a no: never sent twice, and never back in the box once it arrived", async () => {
    let arrives = false;
    const ids: string[] = [];
    server.use(
      http.post('/api/social/messages/send', async ({ request }) => {
        const body = (await request.json()) as { id: string; text: string };
        ids.push(body.id);
        if (arrives)
          talk = {
            ...talk,
            messages: [
              ...talk.messages,
              msg(200, body.text, { id: body.id, mine: true, state: 'sent', at: NOW }),
            ],
          };
        return HttpResponse.error();
      }),
    );
    show('owl');
    const write = await box();
    const send = () => fireEvent.click(screen.getByRole('button', { name: 'Send' }));
    fireEvent.change(write, { target: { value: 'hello?' } });
    send();
    await waitFor(() => expect(said).toHaveLength(1));
    await waitFor(() => expect(write).toHaveValue('hello?'));
    arrives = true;
    send();
    await screen.findByText(/^Sent/);
    expect(ids).toHaveLength(2);
    expect(ids[1]).toBe(ids[0]);
    expect(screen.getAllByText('hello?')).toHaveLength(1);
    expect(write).toHaveValue('');
    expect(said).toHaveLength(1);
  });

  it('one that did not go out says why and goes again', async () => {
    talk.messages = [
      msg(1, 'hi'),
      msg(2, 'x', { mine: true, state: 'failed', why_not: "MetaSync can't be reached." }),
    ];
    show('owl');
    expect(await screen.findByText(/Not sent\. MetaSync can't be reached\./)).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }));
    await waitFor(() => expect(sentTo('again')[0]?.body).toEqual({ id: 'm2' }));
    await waitFor(() => expect(screen.queryByText(/Not sent/)).toBeNull());
  });

  it('is read once it is on the screen, not in a tab in the back', async () => {
    talk.messages = [msg(1, 'a', { unread: true }), msg(7, 'b', { unread: true })];
    let state: DocumentVisibilityState = 'hidden';
    vi.spyOn(document, 'visibilityState', 'get').mockImplementation(() => state);
    show('owl');
    await screen.findByText('b');
    expect(screen.getByText('New')).toBeInTheDocument();
    await new Promise((r) => setTimeout(r, 40));
    expect(sentTo('read')).toHaveLength(0);
    state = 'visible';
    fireEvent(document, new Event('visibilitychange'));
    await waitFor(() => expect(sentTo('read')).toHaveLength(1));
    expect(sentTo('read')[0].body).toEqual({ handle: 'owl', n: 7 });
    // the line above the new ones stays while you're here
    await new Promise((r) => setTimeout(r, 60));
    expect(screen.getByText('New')).toBeInTheDocument();
    expect(sentTo('read')).toHaveLength(1);
  });

  it('no longer friends: readable, nothing to write in', async () => {
    talk.person = { ...OWL, can: 'not_friends', why_not: 'You are no longer friends.' };
    show('owl');
    expect(await box()).toBeDisabled();
    expect(screen.getByRole('status')).toHaveTextContent('You are no longer friends.');
    expect(screen.getByText('hi')).toBeInTheDocument();
  });

  it('too long is counted and not sent', async () => {
    talk.text_max = 20;
    show('owl');
    const write = await box();
    fireEvent.change(write, { target: { value: '🎵'.repeat(20) } });
    expect(screen.getByText('0')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Send' })).toBeEnabled();
    fireEvent.change(write, { target: { value: '🎵'.repeat(21) } });
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled();
    fireEvent.keyDown(write, { key: 'Enter' });
    expect(sentTo('send')).toHaveLength(0);
  });

  it('earlier ones come on top', async () => {
    talk.more = true;
    show('owl');
    fireEvent.click(await screen.findByRole('button', { name: 'Earlier messages' }));
    const old = await screen.findByText('long ago');
    expect(old.compareDocumentPosition(screen.getByText('hi'))).toBe(
      Node.DOCUMENT_POSITION_FOLLOWING,
    );
    expect(screen.queryByRole('button', { name: 'Earlier messages' })).toBeNull();
  });

  it('what they wrote is text, whatever it looks like', async () => {
    talk.messages = [
      msg(1, '<img src=x onerror=alert(1)> https://a.example/x'),
      msg(2, '', { kind: 'other' }),
    ];
    show('owl');
    const link = await screen.findByRole('link', { name: 'https://a.example/x' });
    expect(link).toHaveAttribute('rel', expect.stringContaining('noopener'));
    expect(screen.getByRole('log').querySelector('img')).toBeNull();
    expect(screen.getByText(/A newer version can/)).toBeInTheDocument();
  });

  it('shows the safety code, and clears only here', async () => {
    show('owl');
    fireEvent.click(await screen.findByRole('button', { name: 'About this conversation' }));
    expect(screen.getByText('10011')).toBeInTheDocument();
    fireEvent.click(screen.getByRole('button', { name: 'Clear my copy' }));
    const ask = screen.getByRole('dialog', { name: 'Clear this conversation?' });
    expect(ask).toHaveTextContent('Owl still has their copy');
    expect(sentTo('clear')).toHaveLength(0);
    fireEvent.click(within(ask).getByRole('button', { name: 'Clear my copy' }));
    await waitFor(() => expect(sentTo('clear')[0]?.body).toEqual({ handle: 'owl' }));
    await waitFor(() => expect(screen.queryByText('hi')).toBeNull());
  });
});

it('a message has a name on a plain http address too', () => {
  const real = crypto.randomUUID;
  // @ts-expect-error not there outside https
  crypto.randomUUID = undefined;
  try {
    const ids = [newMessageId(), newMessageId()];
    for (const id of ids)
      expect(id).toMatch(/^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
    expect(ids[0]).not.toBe(ids[1]);
  } finally {
    crypto.randomUUID = real;
  }
});
