/**
 * One store for the open setup flow. The draft survives a closed tab (minus
 * every secret) so "Finish later" picks up where it stopped. The preview
 * never reads or writes that copy.
 */

import { create } from 'zustand';

import type { ReadyRow } from './apply';
import type { Draft, Environment, OpenOptions, StepId } from './types';

import { emptyDraft, visibleSteps } from './plan';

const DRAFT_KEY = 'soulsync:onboarding-draft';

type Pretend = NonNullable<OpenOptions['pretend']>;

export interface OnboardingState {
  open: boolean;
  preview: boolean;
  pretend: Pretend;
  step: StepId;
  env: Environment | null;
  /** service -> url, from the discovery the welcome screen kicks off */
  found: Record<string, string>;
  discovering: boolean;
  draft: Draft;
  rows: ReadyRow[];
  applying: 'idle' | 'running' | 'done';
  /** bumps on every open so screens reset their local state */
  session: number;
  begin: (options: OpenOptions) => void;
  close: () => void;
  go: (step: StepId) => void;
  next: () => void;
  back: () => void;
  update: (fn: (d: Draft) => void) => void;
  setEnv: (env: Environment) => void;
  setFound: (found: Record<string, string>, discovering: boolean) => void;
  setRows: (rows: ReadyRow[], applying: OnboardingState['applying']) => void;
}

/** a copy with every secret blanked, the only thing that touches storage */
export function stripSecrets(d: Draft): Draft {
  return {
    ...d,
    account: { ...d.account, pin: '', password: '' },
    server: { ...d.server, token: '', apiKey: '', password: '', connected: false },
    slskd: { ...d.slskd, apiKey: '', connected: false },
    qobuz: undefined,
    deezerArl: '',
    spotify: { clientId: d.spotify.clientId, clientSecret: '' },
    listenbrainz: { token: '', user: '' },
    lastfm: { ...d.lastfm, apiKey: '' },
    video: {
      tmdbKey: '',
      prowlarr: { ...d.video.prowlarr, apiKey: '' },
      client: { ...d.video.client, password: '', apiKey: '' },
    },
    games: {
      igdbClientId: d.games.igdbClientId,
      igdbClientSecret: '',
      screenscraperUser: d.games.screenscraperUser,
      screenscraperPassword: '',
    },
  };
}

type Loose = Record<string, unknown>;

/** the saved copy with the secrets of a draft still open in this page laid
 *  back over it (#2859). the saved copy has none, so closing the flow and
 *  opening it again (Finish later, the shell closing it) asked for every
 *  password and key again. a field the saved copy changed since stays */
export function keepSecrets(saved: Draft, live: Draft | null): Draft {
  if (!live) return saved;
  const out = structuredClone(saved);
  const walk = (into: Loose, from: Loose, blank: Loose) => {
    for (const key of Object.keys(from)) {
      const f = from[key];
      const b = blank[key];
      if (f && typeof f === 'object' && !Array.isArray(f)) {
        const i = into[key];
        if (i && typeof i === 'object' && b && typeof b === 'object')
          walk(i as Loose, f as Loose, b as Loose);
        // a group the saved copy drops whole (a Qobuz sign-in not sent yet)
        else if (b === undefined && i === undefined) into[key] = structuredClone(f);
      } else if (f !== b && into[key] === b) {
        into[key] = f;
      }
    }
  };
  walk(out as unknown as Loose, live as unknown as Loose, stripSecrets(live) as unknown as Loose);
  return out;
}

/** the real (not preview) draft as this page last had it, secrets and all.
 *  memory only: a reload starts without it, as the reporter asked */
let liveDraft: Draft | null = null;

function loadSaved(): { draft: Draft; step: StepId } | null {
  try {
    const raw = window.localStorage.getItem(DRAFT_KEY);
    if (!raw) return null;
    const saved = JSON.parse(raw) as { draft?: Draft; step?: StepId };
    if (!saved?.draft) return null;
    // a draft from an older build may miss fields, lay it over a fresh one
    const base = emptyDraft();
    const draft = { ...base, ...saved.draft } as Draft;
    for (const key of Object.keys(base) as (keyof Draft)[]) {
      const b = base[key];
      if (b && typeof b === 'object' && !Array.isArray(b))
        (draft as unknown as Record<string, unknown>)[key] = {
          ...(b as object),
          ...(saved.draft as unknown as Record<string, object | undefined>)[key],
        };
    }
    return { draft, step: saved.step ?? 'welcome' };
  } catch {
    return null;
  }
}

function persist(state: Pick<OnboardingState, 'preview' | 'draft' | 'step'>) {
  if (state.preview) return;
  try {
    window.localStorage.setItem(
      DRAFT_KEY,
      JSON.stringify({ draft: stripSecrets(state.draft), step: state.step }),
    );
  } catch {
    // private window, the flow still works without the copy
  }
}

export function forgetSavedDraft() {
  liveDraft = null;
  try {
    window.localStorage.removeItem(DRAFT_KEY);
  } catch {
    // nothing saved to forget
  }
}

/** the steps of this setup. a server set to music only isn't asked what it's
 *  for (#2973) */
export function stepsOf(draft: Draft): StepId[] {
  const steps = visibleSteps(draft.purposes);
  return window.SOULSYNC_MUSIC_ONLY ? steps.filter((id) => id !== 'purpose') : steps;
}

/** the steps around this one, skipping those the purposes rule out */
export function neighbours(step: StepId, draft: Draft): { prev?: StepId; next?: StepId } {
  const steps: StepId[] = ['welcome', ...stepsOf(draft)];
  const i = steps.indexOf(step);
  return { prev: i > 0 ? steps[i - 1] : undefined, next: i >= 0 ? steps[i + 1] : undefined };
}

export const useOnboarding = create<OnboardingState>((set, get) => ({
  open: false,
  preview: false,
  pretend: 'real',
  step: 'welcome',
  env: null,
  found: {},
  discovering: false,
  draft: emptyDraft(),
  rows: [],
  applying: 'idle',
  session: 0,
  begin: (options) => {
    const preview = !!options.preview;
    // A second open must not replace the live inputs with the redacted copy.
    if (!preview && get().open && !get().preview) {
      if (options.startAt) get().go(options.startAt);
      return;
    }
    const saved = preview ? null : loadSaved();
    const draft = saved ? keepSecrets(saved.draft, liveDraft) : emptyDraft();
    // the preview can start on movies and tv, which only shows when it's picked
    if (options.startAt === 'video' && !draft.purposes.includes('video'))
      draft.purposes.push('video');
    let step = options.startAt ?? saved?.step ?? 'welcome';
    if (window.SOULSYNC_MUSIC_ONLY) {
      // a copy from before it was set may be about more, or stand on a step that's gone
      draft.purposes = ['music'];
      if (!stepsOf(draft).includes(step)) step = 'welcome';
    }
    set({
      open: true,
      preview,
      pretend: options.pretend ?? 'real',
      step,
      draft,
      env: null,
      found: {},
      discovering: false,
      rows: [],
      applying: 'idle',
      session: get().session + 1,
    });
    if (!preview) liveDraft = draft;
  },
  close: () => {
    // the open store keeps no secret once closed; a reopen in this page gets
    // them back from liveDraft (#2859)
    set({ open: false, draft: stripSecrets(get().draft) });
  },
  go: (step) => {
    set({ step });
    persist(get());
  },
  next: () => {
    const { next } = neighbours(get().step, get().draft);
    if (next) get().go(next);
  },
  back: () => {
    const { prev } = neighbours(get().step, get().draft);
    if (prev) get().go(prev);
  },
  update: (fn) => {
    const draft = structuredClone(get().draft);
    fn(draft);
    set({ draft });
    if (!get().preview) liveDraft = draft;
    persist(get());
  },
  setEnv: (env) => {
    set({ env });
  },
  setFound: (found, discovering) => {
    set({ found, discovering });
  },
  setRows: (rows, applying) => {
    set({ rows, applying });
  },
}));
