/**
 * the equalizer for the dock player (static/media-player-v2.js), through
 * window.SoulSyncEqualizer: /player's own, so a curve set in one plays in
 * both. the panel is loaded the first time it's opened.
 */

import { NO_EFFECTS } from '@/routes/player/-engine/effects';
import {
  adoptEqualizer,
  applyEqToChain,
  buildEqChain,
  type EqAudioChain,
  eqHeard,
  eqName,
  getActiveEqProfile,
  setEffects,
  setEqEnabled,
  subscribeEq,
} from '@/routes/player/-engine/eq';

let shut: (() => void) | null = null;

/** the equalizer on a graph of the dock's, heard as it's changed */
function attach(ctx: AudioContext): EqAudioChain {
  const chain = buildEqChain(ctx);
  applyEqToChain(chain, ctx, getActiveEqProfile(), true);
  const off = subscribeEq(() => {
    if (ctx.state === 'closed') off();
    else applyEqToChain(chain, ctx);
  });
  return chain;
}

export function close() {
  shut?.();
  shut = null;
}

async function toggle() {
  if (shut) {
    close();
    return;
  }
  let gone = false;
  shut = () => (gone = true);
  const { mountPanel } = await import('./host');
  if (!gone) shut = mountPanel(close);
}

export const dockEqualizer = {
  adopt: adoptEqualizer,
  attach,
  close,
  /** is there anything of it to hear? the effects work with the bands off */
  isHeard: () => eqHeard(),
  isOn: () => getActiveEqProfile().enabled,
  isOpen: () => shut !== null,
  name: () => eqName(),
  reset: () => {
    setEqEnabled(false);
    setEffects(NO_EFFECTS);
  },
  setOn: setEqEnabled,
  subscribe: subscribeEq,
  toggle,
};

export function installDockEqualizer() {
  window.SoulSyncEqualizer = dockEqualizer;
  window.npv2SyncEqualizer?.();
}
