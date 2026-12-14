import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { HttpResponse, http } from 'msw';
import { afterEach, describe, expect, it } from 'vitest';

import { server } from '@/test/msw';

import { LiveGroupAccess } from './live-group-access';

afterEach(cleanup);

const answer = (rules: {
  templates: Record<string, unknown>;
  profiles: Record<string, unknown>;
}) => ({
  success: true,
  rules,
  groups: [
    { name: 'Kids', channels: 4 },
    { name: 'Adult', channels: 2 },
  ],
  channels: 6,
  templates: [{ id: 2, name: 'Kids template', sees: Object.keys(rules.templates).length ? 4 : 6 }],
  profiles: [
    { id: 5, name: 'Bea', template_id: 2, is_admin: false, sees: 4, rule_from: 'template' },
    { id: 6, name: 'Max', template_id: null, is_admin: false, sees: 6, rule_from: null },
  ],
});

describe('who sees which live tv groups (#2696)', () => {
  it('a click cycles a cell Allow → Deny → not set, saved each time, with the count it leaves', async () => {
    let rules = {
      templates: {} as Record<string, unknown>,
      profiles: {} as Record<string, unknown>,
    };
    const puts: unknown[] = [];
    server.use(
      http.get('*/api/live/group-access', () => HttpResponse.json(answer(rules))),
      http.put('*/api/live/group-access', async ({ request }) => {
        const body = (await request.json()) as { rules: typeof rules };
        puts.push(body.rules);
        rules = body.rules;
        return HttpResponse.json(answer(rules));
      }),
    );
    render(<LiveGroupAccess />);
    const cell = await screen.findByRole('button', { name: 'Kids template, Kids: not set' });
    expect(screen.getByText(/sees 6 of 6/)).toBeTruthy();
    fireEvent.click(cell);
    await waitFor(() => expect(puts).toHaveLength(1));
    expect(puts[0]).toEqual({ templates: { '2': { allow: ['Kids'], deny: [] } }, profiles: {} });
    expect(await screen.findByText(/sees 4 of 6/)).toBeTruthy();
    fireEvent.click(await screen.findByRole('button', { name: 'Kids template, Kids: allow' }));
    await waitFor(() => expect(puts).toHaveLength(2));
    expect(puts[1]).toEqual({ templates: { '2': { allow: [], deny: ['Kids'] } }, profiles: {} });
  });

  it('gives one profile its own column', async () => {
    let rules = {
      templates: {} as Record<string, unknown>,
      profiles: {} as Record<string, unknown>,
    };
    server.use(
      http.get('*/api/live/group-access', () => HttpResponse.json(answer(rules))),
      http.put('*/api/live/group-access', async ({ request }) => {
        rules = ((await request.json()) as { rules: typeof rules }).rules;
        return HttpResponse.json(answer(rules));
      }),
    );
    render(<LiveGroupAccess />);
    fireEvent.change(await screen.findByRole('combobox'), { target: { value: '6' } });
    expect(await screen.findByRole('button', { name: 'Max, Kids: not set' })).toBeTruthy();
    expect(rules.profiles).toEqual({ '6': { allow: [], deny: [] } });
  });

  it('a lineup with no groups says where groups come from', async () => {
    server.use(
      http.get('*/api/live/group-access', () =>
        HttpResponse.json({ ...answer({ templates: {}, profiles: {} }), groups: [] }),
      ),
    );
    render(<LiveGroupAccess />);
    expect(await screen.findByText(/group-title gives them/)).toBeTruthy();
  });
});
