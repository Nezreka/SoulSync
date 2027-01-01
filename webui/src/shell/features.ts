/**
 * What this profile chose to see (#1909).
 *
 * The server owns the list (core/ui_features.py). This keeps the current
 * answer, hides what's off in the sidebar, and tells the React pages through
 * window.SoulSyncFeatures + an event. It's a preference, not access: a hidden
 * page still opens from a link, permissions stay in init.js. An admin can
 * set it for a profile and lock it (#2157); a locked profile gets no
 * Customize at all, there's nothing for it to change (#2164).
 *
 * The last answer is cached in localStorage so the inline script under the
 * sidebar can hide the same items before first paint. Without that every
 * page load would flash the full sidebar and then shrink it.
 */

import { t as i18nT } from '@/i18n';

import { refreshHiddenPageNote, watchHiddenPageNote } from './hidden-page-note';

export const FEATURES_CHANGED_EVENT = 'ss:features-changed';
export const FEATURES_CACHE_KEY = 'ss_features';
const HIDDEN = 'nav-feature-hidden';
/** on <html> while an admin has this profile locked: css drops Customize */
export const LOCKED_ATTR = 'data-features-locked';

export interface FeatureDef {
  id: string;
  label: string;
  desc: string;
  group: string;
  pages: string[];
  /** lives under another feature (charts under discover): off with it */
  parent?: string;
}

export interface FeaturesPayload {
  /** false until this profile saves a choice; the dashboard offers the picker */
  chosen?: boolean;
  /** an admin set it and locked it (#2157): shown, not changeable */
  locked?: boolean;
  /** never chose, so it follows what an admin set for new profiles */
  follows_default?: boolean;
  /** the switches worth showing this profile (the server's call) */
  offered?: string[];
  /** admin view only (#2164): what the admin set, what a lock shows */
  set_off?: string[];
  /** admin view only: the admin saved a set for this profile */
  admin_set?: boolean;
  /** admin view only: the member's own pick, null when they never made one */
  own_off?: string[] | null;
  /** admins only, per side (podcasts, audiobooks, video, games): off for the
   *  server (#2783), and how many others would lose it (#3051) */
  background?: Record<
    string,
    { paused: boolean; everyone_hid: boolean; off?: boolean; others?: number }
  >;
  /** the sides off for the whole server, for everyone (#2783) */
  sides_off?: string[];
  /** false when the audio menu has nothing left for this profile: music is off
   *  for the server and podcasts and audiobooks aren't there either (#3051) */
  audio_menu?: boolean;
  /** admins only: every side but music off with one switch (#2973). `fixed` is
   *  SOULSYNC_MUSIC_ONLY on the server, `others` the people who'd lose a side */
  music_only?: { on: boolean; fixed: boolean; others: number };
  features: FeatureDef[];
  groups: { id: string; label: string }[];
  presets: { id: string; label: string; desc: string; off: string[] }[];
  off: string[];
  preset: string;
  hidden_pages: string[];
}

export type FeaturesSave =
  | { off: string[] }
  | { preset: string }
  | { purposes: string[] }
  | { reset: true };

interface State {
  loaded: boolean;
  payload: FeaturesPayload | null;
  off: string[];
  hiddenPages: string[];
}

const state: State = { loaded: false, payload: null, off: [], hiddenPages: [] };

/** what `off` says when there is no audio side to be on (#3051) */
export const NO_AUDIO = 'audio_menu';

/** hiding the video side moved this tab to music. turning it back on undoes
 *  that, or the sidebar stays on a side with nothing in it (#2157). */
let movedOffVideo = false;

type SideGlobals = {
  _switchAppSide?: (s: string, o?: object) => void;
  profileAllowedSides?: () => string;
};

function readCache(): { off: string[]; pages: string[]; locked: boolean } {
  try {
    const raw = JSON.parse(localStorage.getItem(FEATURES_CACHE_KEY) || 'null') as {
      off?: unknown;
      pages?: unknown;
      locked?: unknown;
    } | null;
    const list = (v: unknown) => (Array.isArray(v) ? v.map(String) : []);
    return { off: list(raw?.off), pages: list(raw?.pages), locked: raw?.locked === true };
  } catch {
    return { off: [], pages: [], locked: false };
  }
}

function writeCache(off: string[], pages: string[], locked: boolean): void {
  try {
    localStorage.setItem(FEATURES_CACHE_KEY, JSON.stringify({ off, pages, locked }));
  } catch {
    /* storage blocked: the sidebar just flashes once per load */
  }
}

function navPage(btn: Element): string {
  return (
    btn.getAttribute('data-page') ||
    btn.getAttribute('data-video-page') ||
    btn.getAttribute('data-games-page') ||
    ''
  );
}

/** a section title with nothing visible under it goes too */
export function refreshSectionLabels(root: ParentNode = document): void {
  root.querySelectorAll<HTMLElement>('.sidebar-nav .nav-section-label').forEach((label) => {
    let el = label.nextElementSibling as HTMLElement | null;
    let any = false;
    while (el && !el.classList.contains('nav-section-label')) {
      if (
        el.classList.contains('nav-button') &&
        // a hub only stands in for its pages, and those are counted themselves
        !el.classList.contains('nav-hub') &&
        !el.classList.contains(HIDDEN) &&
        el.style.display !== 'none'
      ) {
        any = true;
        break;
      }
      el = el.nextElementSibling as HTMLElement | null;
    }
    label.classList.toggle(HIDDEN, !any);
  });
}

/** hide what's off. safe to call again at any time. */
export function applyFeatures(
  off: string[],
  hiddenPages: string[],
  root: Document = document,
): void {
  const pages = new Set(hiddenPages);
  root.documentElement.setAttribute('data-features-off', off.join(' '));
  root.querySelectorAll<HTMLElement>('.sidebar-nav .nav-button').forEach((btn) => {
    btn.classList.toggle(HIDDEN, pages.has(navPage(btn)));
  });
  refreshSectionLabels(root);

  const g = window as SideGlobals;
  const sides = typeof g.profileAllowedSides === 'function' ? g.profileAllowedSides() : 'both';
  // a video-only profile can't hide its only side: music is a side it can't
  // open, so it would land on an empty sidebar with no way back (#2157)
  const videoOff = off.includes('video') && sides !== 'video';
  const gamesOff = off.includes('games');
  // music off for the server, and nothing else in its menu: the same goes for
  // the audio side, as long as there's another one to be on (#3051)
  const elsewhere = !videoOff && sides !== 'music' ? 'video' : gamesOff ? null : 'games';
  const audioOff = off.includes(NO_AUDIO) && elsewhere !== null;
  const toggle = root.querySelector('.side-toggle');
  if (toggle) {
    const btns = toggle.querySelectorAll<HTMLElement>('.side-toggle-btn');
    if (btns.length) {
      toggle.querySelector('[data-side-target="music"]')?.classList.toggle(HIDDEN, audioOff);
      toggle.querySelector('[data-side-target="video"]')?.classList.toggle(HIDDEN, videoOff);
      toggle.querySelector('[data-side-target="games"]')?.classList.toggle(HIDDEN, gamesOff);
      let shown = 0;
      btns.forEach((sb) => {
        if (!sb.classList.contains(HIDDEN) && sb.style.display !== 'none') shown += 1;
      });
      toggle.classList.toggle(HIDDEN, shown <= 1);
      toggle.setAttribute('data-visible-sides', String(shown));
    } else {
      toggle.classList.toggle(HIDDEN, videoOff);
    }
  }
  const side = root.body?.getAttribute('data-side');
  const sw = g._switchAppSide;
  if (audioOff && side === 'music') {
    if (typeof sw === 'function') sw(elsewhere, { force: true, sameMenu: true });
  } else if (videoOff && side === 'video') {
    if (typeof sw === 'function') sw(audioOff ? 'games' : 'music', { force: true });
    movedOffVideo = !audioOff;
  } else if (gamesOff && side === 'games') {
    if (typeof sw === 'function')
      sw(sides === 'video' || audioOff ? 'video' : 'music', { force: true });
  } else if (!videoOff && side !== 'video' && (movedOffVideo || sides === 'video')) {
    movedOffVideo = false;
    if (typeof sw === 'function') sw('video', { force: true });
  } else if (!videoOff) {
    movedOffVideo = false;
  }
}

/** for tests: forget a side move from an earlier case */
export function resetSideMemory(): void {
  movedOffVideo = false;
}

/** a locked profile has nothing to change, so Customize goes away (#2164).
 *  the attribute on <html> also covers the button in Settings and the
 *  pre-paint replay in index.html sets it from the cache. */
export function renderCustomizeLock(locked: boolean, root: Document = document): void {
  root.documentElement.toggleAttribute(LOCKED_ATTR, locked);
  const box = root.querySelector<HTMLElement>('.sidebar-customize');
  if (box) box.hidden = locked;
}

function publish(payload: FeaturesPayload): void {
  state.loaded = true;
  state.payload = payload;
  // a side that's off for the server is off here too, whatever they picked
  state.off = [
    ...new Set([
      ...payload.off,
      ...(payload.sides_off ?? []),
      ...(payload.audio_menu === false ? [NO_AUDIO] : []),
    ]),
  ];
  state.hiddenPages = payload.hidden_pages.slice();
  writeCache(state.off, state.hiddenPages, !!payload.locked);
  applyFeatures(state.off, state.hiddenPages);
  refreshNote();
  // a locked profile has nothing to choose, so no offer either
  renderOffer(payload.locked ? true : payload.chosen);
  renderCustomizeLock(!!payload.locked);
  window.dispatchEvent(new CustomEvent(FEATURES_CHANGED_EVENT, { detail: { off: state.off } }));
}

async function readJson(res: Response): Promise<FeaturesPayload> {
  const data = (await res.json().catch(() => null)) as
    | (FeaturesPayload & { success?: boolean; error?: string })
    | null;
  if (!res.ok || !data?.success) throw new Error(data?.error || `HTTP ${res.status}`);
  return data;
}

/** ask the server for this profile's answer. called on boot and on every
 *  profile switch, after init.js has applied the permissions. */
export async function loadFeatures(): Promise<FeaturesPayload | null> {
  try {
    const payload = await readJson(
      await fetch('/api/profiles/me/features', { headers: { Accept: 'application/json' } }),
    );
    publish(payload);
    return payload;
  } catch {
    // keep whatever the cache showed. a failed read never empties the app.
    return state.payload;
  }
}

export async function saveFeatures(body: FeaturesSave): Promise<FeaturesPayload> {
  const res = await fetch('/api/profiles/me/features', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json', Accept: 'application/json' },
    body: JSON.stringify(body),
  });
  // an admin locked it since this tab loaded: show the locked state
  if (res.status === 403) void loadFeatures();
  const payload = await readJson(res);
  publish(payload);
  return payload;
}

export function isFeatureOn(id: string): boolean {
  return !state.off.includes(id);
}

export function getFeatures(): {
  loaded: boolean;
  off: string[];
  /** the pages hidden right now (the cache until the server answers). the
   *  landing page skips them (profile-nav.js, #2154) */
  hiddenPages: string[];
  payload: FeaturesPayload | null;
} {
  return {
    loaded: state.loaded,
    off: state.off.slice(),
    hiddenPages: state.hiddenPages.slice(),
    payload: state.payload,
  };
}

/** before the server answers, trust the cache so React's first render
 *  matches the sidebar the inline script already trimmed. */
export function primeFromCache(): void {
  const cached = readCache();
  state.off = cached.off;
  state.hiddenPages = cached.pages;
  if (document.documentElement) {
    document.documentElement.setAttribute('data-features-off', cached.off.join(' '));
    document.documentElement.toggleAttribute(LOCKED_ATTR, cached.locked);
  }
}

export interface SoulSyncFeaturesApi {
  load: typeof loadFeatures;
  save: typeof saveFeatures;
  isOn: typeof isFeatureOn;
  get: typeof getFeatures;
  apply: () => void;
}

declare global {
  interface Window {
    SoulSyncFeatures?: SoulSyncFeaturesApi;
    openFeaturePicker?: () => void;
  }
}

/** turn one feature back on, from the hidden-page note */
export function showFeature(id: string): Promise<FeaturesPayload> {
  // their own pick: state.off has the server's sides in it too
  const own = state.payload?.off ?? state.off;
  return saveFeatures({ off: own.filter((x) => x !== id) });
}

/** back to what an admin set for new profiles (everything, if nothing) */
export function resetFeatures(): Promise<FeaturesPayload> {
  return saveFeatures({ reset: true });
}

function refreshNote(): void {
  // a locked profile can't turn it back on, so the note offers nothing
  refreshHiddenPageNote(state.payload, state.payload?.locked ? null : showFeature);
}

const OFFER_CLASS = 'sidebar-customize-offer';

/** once per profile, until they pick anything (keep everything counts):
 *  people who installed before #1909 never see setup again, so the
 *  customize button says what it's for, right where it lives */
export function renderOffer(chosen: boolean | undefined, root: Document = document): void {
  const box = root.querySelector<HTMLElement>('.sidebar-customize');
  if (!box) return;
  const existing = box.querySelector(`.${OFFER_CLASS}`);
  const offer = chosen === false;
  box.classList.toggle('has-offer', offer);
  if (!offer) {
    existing?.remove();
    return;
  }
  if (existing) return;
  const card = root.createElement('div');
  card.className = OFFER_CLASS;
  const title = root.createElement('strong');
  title.textContent = i18nT('shellWindows.features.offerTitle', {
    defaultValue: 'Only use part of SoulSync?',
  });
  const text = root.createElement('span');
  text.textContent = i18nT('shellWindows.features.offerText', {
    defaultValue: 'Hide the rest. It keeps working and comes back any time.',
  });
  const keep = root.createElement('button');
  keep.type = 'button';
  keep.className = 'sidebar-customize-keep';
  keep.textContent = i18nT('shellWindows.features.keepEverything', {
    defaultValue: 'Keep everything',
  });
  keep.addEventListener('click', () => {
    keep.disabled = true;
    saveFeatures({ preset: 'full' }).catch(() => {
      keep.disabled = false;
    });
  });
  card.append(title, text, keep);
  box.prepend(card);
}

export function installFeatures(): void {
  primeFromCache();
  watchHiddenPageNote(refreshNote);
  window.SoulSyncFeatures = {
    load: loadFeatures,
    save: saveFeatures,
    isOn: isFeatureOn,
    get: getFeatures,
    // init.js re-runs the permission filter on a profile switch; this puts
    // the feature filter back on top of it
    apply: () => applyFeatures(state.off, state.hiddenPages),
  };
}
