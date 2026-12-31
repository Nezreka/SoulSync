/**
 * a person's own equalizer curves, kept on the server so every browser and
 * app of theirs has the same list. a change shows at once and is sent a
 * moment later: dragging a band is a hundred changes.
 */

import { useSyncExternalStore } from 'react';

import { apiClient } from '@/app/api-client';

import { cleanFilters, type EqFilter, PREAMP_MAX, PREAMP_MIN } from './peq';

export interface EqCurve {
  id: string;
  name: string;
  preampDb: number;
  filters: EqFilter[];
}

export interface CurvesState {
  curves: EqCurve[];
  loaded: boolean;
  /** the server didn't take the last change: it's only here */
  unsaved: string | null;
}

export function cleanCurve(raw: unknown): EqCurve | null {
  const c = raw as Partial<EqCurve> | null;
  if (!c || typeof c.id !== 'string' || !c.id || typeof c.name !== 'string') return null;
  const preamp = Number(c.preampDb) || 0;
  return {
    id: c.id,
    name: c.name,
    preampDb: Math.max(PREAMP_MIN, Math.min(PREAMP_MAX, preamp)),
    filters: cleanFilters(c.filters),
  };
}

export const newCurveId = () =>
  `c${Date.now().toString(36)}${Math.random().toString(36).slice(2, 8)}`;

let state: CurvesState = { curves: [], loaded: false, unsaved: null };
const listeners = new Set<() => void>();
const waiting = new Map<string, { curve: EqCurve; timer: ReturnType<typeof setTimeout> }>();
const SEND_AFTER = 600;

function set(next: Partial<CurvesState>) {
  state = { ...state, ...next };
  for (const fn of listeners) fn();
}

export const curvesState = (): CurvesState => state;
const subscribe = (fn: () => void) => {
  listeners.add(fn);
  return () => void listeners.delete(fn);
};
export const useEqCurves = (): CurvesState => useSyncExternalStore(subscribe, curvesState);

const byName = (list: EqCurve[]) => [...list].sort((a, b) => a.name.localeCompare(b.name));

/** the list as the server has it, with what hasn't reached it yet on top */
export async function loadCurves(): Promise<EqCurve[]> {
  try {
    const got = await apiClient.get('player/eq-curves').json<{ curves?: unknown[] }>();
    const theirs = (got.curves ?? []).map(cleanCurve).filter((c): c is EqCurve => c !== null);
    const mine = [...waiting.values()].map((w) => w.curve);
    const kept = theirs.filter((c) => !mine.some((m) => m.id === c.id));
    set({ curves: byName([...kept, ...mine]), loaded: true });
  } catch {
    set({ loaded: true });
  }
  return state.curves;
}

async function send(curve: EqCurve) {
  const { id, ...rest } = curve;
  try {
    await apiClient.put(`player/eq-curves/${id}`, { json: rest });
    if (state.unsaved) set({ unsaved: null });
  } catch (e) {
    const answer = await (e as { response?: Response }).response?.json?.().catch(() => null);
    set({
      unsaved: (answer as { error?: string } | null)?.error || "The server can't be reached.",
    });
  }
}

/** a new curve, or a change to one */
export function keepCurve(curve: EqCurve) {
  const have = waiting.get(curve.id);
  if (have) clearTimeout(have.timer);
  waiting.set(curve.id, {
    curve,
    timer: setTimeout(() => {
      waiting.delete(curve.id);
      void send(curve);
    }, SEND_AFTER),
  });
  set({ curves: byName([...state.curves.filter((c) => c.id !== curve.id), curve]) });
}

export async function deleteCurve(id: string) {
  const have = waiting.get(id);
  if (have) clearTimeout(have.timer);
  waiting.delete(id);
  const before = state.curves;
  set({ curves: before.filter((c) => c.id !== id) });
  try {
    await apiClient.delete(`player/eq-curves/${id}`);
  } catch {
    set({ curves: before, unsaved: "The server can't be reached." });
  }
}

export function resetCurvesForTests() {
  for (const w of waiting.values()) clearTimeout(w.timer);
  waiting.clear();
  state = { curves: [], loaded: false, unsaved: null };
}
