/**
 * the few rules for what other people get to see. everybody agrees once: the
 * first profile, friend request, message or published playlist is answered
 * with "rules", the sheet asks (-ui/rules-host.tsx), and after a yes the same
 * call goes out again.
 */

import { queryOptions } from '@tanstack/react-query';
import { HTTPError } from 'ky';
import { useSyncExternalStore } from 'react';

import { apiClient, readJson, SaidNo } from '@/app/api-client';

export interface Rules {
  accepted: boolean;
  version: number;
  title: string;
  intro: string;
  rules: string[];
  outro: string;
  terms_url: string;
  /** what a report can be about */
  reasons: { id: string; words: string }[];
  note_max: number;
  messages_max: number;
}

export const rulesQuery = () =>
  queryOptions({
    queryKey: ['player', 'sharing-rules'],
    queryFn: () => readJson<Rules>(apiClient.get('social/rules')),
    staleTime: Infinity,
    retry: false,
  });

export const acceptRules = (version: number) =>
  readJson<{ ok: boolean }>(apiClient.post('social/rules/accept', { json: { version } }));

let asked: { answer: (yes: boolean) => void; said: Promise<boolean> } | null = null;
const hosts = new Set<() => void>();
const emit = () => hosts.forEach((h) => h());

/** two things sent at once are one question */
function ask(): Promise<boolean> {
  if (!asked) {
    let answer: (yes: boolean) => void = () => {};
    const said = new Promise<boolean>((done) => {
      answer = done;
    });
    asked = { answer, said };
    emit();
  }
  return asked.said;
}

export function answerRules(yes: boolean) {
  const was = asked;
  asked = null;
  emit();
  was?.answer(yes);
}

// one function for good: a new one with every draw would leave and come back,
// and leaving is an answer
const host = (l: () => void) => {
  hosts.add(l);
  return () => {
    hosts.delete(l);
    // the page went away with the question open: that's no yes
    if (!hosts.size && asked) answerRules(false);
  };
};
export const useRulesAsked = () => useSyncExternalStore(host, () => asked !== null);

/** something other people will see. asks about the rules when it has to */
export async function withRules<T>(go: () => Promise<T>): Promise<T> {
  try {
    return await go();
  } catch (e) {
    const code = e instanceof HTTPError ? (e.data as { code?: unknown } | undefined)?.code : null;
    if (code !== 'rules' || !hosts.size) throw e;
    if (!(await ask())) throw new SaidNo('Nothing was shared. It needs a yes to the rules first.');
    return go();
  }
}
