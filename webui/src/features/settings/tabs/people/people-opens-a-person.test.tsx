/**
 * A click on a person opens their sheet, with nothing stood in for the editor:
 * both halves had their tests, each with a stand-in for the other, and in
 * 3.8.0 a click did nothing (#3198).
 */

import { act, configure, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, expect, it } from 'vitest';

import { HttpResponse, http, server } from '@/test/msw';

import { settingsStore } from '../../settings-store';
import { FIXTURE, servePeople, signInAs } from './__fixtures__/people-msw';
import { closePersonEditor } from './editor';
import FIX from './editor/__fixtures__/permissions.json';
import { PeopleTab } from './people-tab';

configure({ asyncUtilTimeout: 5000 });
beforeEach(() => signInAs(true));
afterEach(() => {
  act(() => closePersonEditor());
  delete (window as unknown as Record<string, unknown>).getCurrentProfileContext;
});

it('opens the sheet of the person who was clicked, also the second time', async () => {
  servePeople();
  const asked: string[] = [];
  server.use(
    http.get('/api/profiles/:id/permissions', ({ params }) => {
      asked.push(String(params.id));
      return HttpResponse.json(FIX.maya);
    }),
    http.get('/api/profiles/:id/features', () => HttpResponse.json(FIXTURE.features)),
  );
  render(<PeopleTab store={settingsStore} opened={1} active />);
  fireEvent.click(await screen.findByText('Maya', { selector: 'div' }));
  expect(await screen.findByRole('tablist', { name: 'Categories' })).toBeInTheDocument();
  expect(asked.at(-1)).toBe('3');

  act(() => closePersonEditor());
  expect(screen.queryByRole('tablist', { name: 'Categories' })).toBeNull();
  fireEvent.click(screen.getByText('Maya', { selector: 'div' }));
  expect(await screen.findAllByRole('tablist', { name: 'Categories' })).toHaveLength(1);
});
