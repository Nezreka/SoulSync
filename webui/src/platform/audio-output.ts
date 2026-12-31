/**
 * which speakers or headphones this browser plays through, for both players:
 * the dock (static/media-player.js, through window.SoulSyncAudioOutput) and
 * /player. one choice per browser, kept for the next visit.
 *
 * sound leaves in two ways: a media element on its own, and a web audio graph
 * once an equalizer or a visual needs one. an element is moved with its
 * setSinkId; a graph with its context's, or, where contexts have none
 * (firefox), through an element that plays the graph's stream.
 *
 * the chosen one unplugged: the default plays, it's said once, and the choice
 * is kept for when it's back.
 */
import { useSyncExternalStore } from 'react';

import { letTheMicrophoneIn } from './ios-audio';

export interface AudioOutput {
  id: string;
  label: string;
}

export interface OutputState {
  /** null: the system's default */
  chosen: AudioOutput | null;
  /** the chosen one isn't connected: the default plays */
  missing: boolean;
  outputs: AudioOutput[];
  /** there may be more than these. ask: the browser has a picker of its own;
   *  allow: it names them only once the microphone is allowed */
  more: 'ask' | 'allow' | null;
}

type WithSink = { setSinkId?: (id: string) => Promise<void> };
type Say = (text: string) => void;

const KEY = 'soulsync-audio-output';
const DEFAULTS = new Set(['', 'default', 'communications']);

function saved(): AudioOutput | null {
  try {
    const o = JSON.parse(localStorage.getItem(KEY) ?? 'null') as Partial<AudioOutput> | null;
    return o?.id ? { id: String(o.id), label: String(o.label || 'The chosen output') } : null;
  } catch {
    return null;
  }
}

let state: OutputState = { chosen: saved(), missing: false, outputs: [], more: null };
/** the missing one was already named */
let told = false;
const elements = new Map<WeakRef<HTMLMediaElement>, Say>();
interface Graph {
  /** what the graph plays into, in place of ctx.destination */
  out: AudioNode;
  /** the element that plays its stream, for a context that can't be moved */
  through: { el: HTMLAudioElement; node: AudioNode } | null;
}
const graphs = new Map<AudioContext, Graph>();
const listeners = new Set<() => void>();

function set(next: Partial<OutputState>) {
  state = { ...state, ...next };
  for (const fn of listeners) fn();
}

export function subscribeOutput(fn: () => void): () => void {
  listeners.add(fn);
  return () => listeners.delete(fn);
}
export const outputState = (): OutputState => state;
export const useAudioOutput = (): OutputState => useSyncExternalStore(subscribeOutput, outputState);
/** what plays now: the chosen output's id, or '' for the default */
export const outputInUse = (): string => (state.chosen && !state.missing ? state.chosen.id : '');

/** can this browser play anywhere but its default? */
export function canPickOutput(): boolean {
  return (
    typeof HTMLMediaElement !== 'undefined' &&
    typeof (HTMLMediaElement.prototype as WithSink).setSinkId === 'function' &&
    typeof navigator.mediaDevices?.enumerateDevices === 'function'
  );
}

const move = (what: HTMLMediaElement | AudioContext, id: string) =>
  (what as unknown as Required<WithSink>).setSinkId(id);

async function moveGraph(ctx: AudioContext, graph: Graph, id: string) {
  if ((ctx as WithSink).setSinkId) return move(ctx, id);
  let to: AudioNode = ctx.destination;
  if (id) {
    if (!graph.through) {
      const node = ctx.createMediaStreamDestination();
      const el = document.createElement('audio');
      el.srcObject = node.stream;
      graph.through = { el, node };
    }
    await move(graph.through.el, id);
    await graph.through.el.play();
    to = graph.through.node;
  } else graph.through?.el.pause();
  graph.out.disconnect();
  graph.out.connect(to);
}

/** everything that plays, onto this one. throws when it can't be */
async function moveAll(id: string) {
  const moves: Promise<void>[] = [];
  for (const [ref] of elements) {
    const el = ref.deref();
    if (!el) elements.delete(ref);
    else moves.push(move(el, id));
  }
  for (const [ctx, graph] of graphs) {
    if (ctx.state === 'closed') graphs.delete(ctx);
    else moves.push(moveGraph(ctx, graph, id));
  }
  await Promise.all(moves);
}

function lost(say?: Say) {
  if (!state.missing) {
    told = false;
    set({ missing: true });
    void moveAll('').catch(() => undefined);
  }
  if (say && !told && state.chosen) {
    told = true;
    say(`${state.chosen.label} isn't connected. Playing on the default output.`);
  }
}

/** who to tell: whoever is playing now */
function playing(): Say | undefined {
  for (const [ref, say] of elements) if (ref.deref()?.paused === false) return say;
  return undefined;
}

const toast: Say = (text) => window.showToast?.(text, 'info');

/** this element plays on the chosen output from now on */
export function onOutput(el: HTMLMediaElement, say: Say = toast) {
  if (!canPickOutput()) return;
  listen();
  for (const [ref] of elements) if (!ref.deref()) elements.delete(ref);
  elements.set(new WeakRef(el), say);
  el.addEventListener('play', () => {
    if (state.missing) lost(say);
  });
  const id = outputInUse();
  if (id) move(el, id).catch(() => lost(playing()));
}

/** where a web audio graph's sound goes, in place of ctx.destination */
export function speakers(ctx: AudioContext): AudioNode {
  if (!canPickOutput()) return ctx.destination;
  listen();
  const have = graphs.get(ctx);
  if (have) return have.out;
  const out = ctx.createGain();
  out.connect(ctx.destination);
  const graph = { out, through: null };
  graphs.set(ctx, graph);
  const id = outputInUse();
  if (id) moveGraph(ctx, graph, id).catch(() => lost(playing()));
  return out;
}

/** the outputs there are, as far as the browser names them */
export async function refreshOutputs(): Promise<void> {
  if (!canPickOutput()) return;
  listen();
  const all = await navigator.mediaDevices.enumerateDevices().catch(() => []);
  const named = all.filter((d) => d.kind === 'audiooutput' && !DEFAULTS.has(d.deviceId));
  const outputs = named.map((d, i) => ({ id: d.deviceId, label: d.label || `Output ${i + 1}` }));
  const asks = 'selectAudioOutput' in navigator.mediaDevices;
  set({ outputs, more: asks ? 'ask' : named.some((d) => d.label) ? null : 'allow' });
  if (!state.chosen) return;
  const there = outputs.some((o) => o.id === state.chosen!.id);
  // no names, no answer: a browser that hides them says nothing about this one
  if (!there && outputs.length) lost(playing());
  else if (there && state.missing) await chooseOutput(state.chosen);
}

/** play on this one (null: the default). false when it couldn't be */
export async function chooseOutput(output: AudioOutput | null): Promise<boolean> {
  try {
    await moveAll(output?.id ?? '');
  } catch {
    // back to what played before
    await moveAll(outputInUse()).catch(() => undefined);
    return false;
  }
  told = false;
  try {
    if (output) localStorage.setItem(KEY, JSON.stringify(output));
    else localStorage.removeItem(KEY);
  } catch {
    /* no storage: until the page is left */
  }
  set({ chosen: output, missing: false });
  return true;
}

/** see more outputs: the browser's own picker, or its leave to name them.
 *  from a click only. false when it was refused */
export async function moreOutputs(): Promise<boolean> {
  const media = navigator.mediaDevices as MediaDevices & {
    selectAudioOutput?: () => Promise<MediaDeviceInfo>;
  };
  try {
    if (media.selectAudioOutput) {
      const d = await media.selectAudioOutput();
      const ok = await chooseOutput(
        DEFAULTS.has(d.deviceId) ? null : { id: d.deviceId, label: d.label || 'Chosen output' },
      );
      await refreshOutputs();
      return ok;
    }
    // nothing is recorded: the leave is what names the speakers
    letTheMicrophoneIn(navigator);
    const stream = await media.getUserMedia({ audio: true });
    for (const track of stream.getTracks()) track.stop();
    await refreshOutputs();
    return true;
  } catch {
    return false;
  }
}

let listening = false;
function listen() {
  if (listening) return;
  listening = true;
  navigator.mediaDevices.addEventListener?.('devicechange', () => void refreshOutputs());
}

/** the dock player is plain scripts: it reaches this through window */
export function installDockOutput() {
  window.SoulSyncAudioOutput = {
    canPickOutput,
    chooseOutput,
    moreOutputs,
    outputState,
    refreshOutputs,
    speakers,
    subscribeOutput,
  };
  for (const id of ['audio-player', 'audio-player-xfade']) {
    const el = document.getElementById(id);
    if (el instanceof HTMLMediaElement) onOutput(el);
  }
}

export function resetOutputForTests() {
  state = { chosen: saved(), missing: false, outputs: [], more: null };
  told = false;
  listening = false;
  elements.clear();
  graphs.clear();
  listeners.clear();
}
