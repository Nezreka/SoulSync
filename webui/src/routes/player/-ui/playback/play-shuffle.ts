import { startShuffle } from '../../-lib/shuffle';
import { getEngine, playItems } from './use-player';

/** play everything a view of the library matches, shuffled. it goes on until
 *  every song had its turn, and then again. false: there's nothing to play */
export async function playShuffle(view: Record<string, string> = {}): Promise<boolean> {
  const { items, source } = await startShuffle(view);
  if (!items.length) return false;
  // all of it is in the queue already: a queue like any other
  playItems(items, 0, { source: source.after ? source : null });
  getEngine().toggleShuffle();
  return true;
}
