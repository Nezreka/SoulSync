/** every stage this player can draw, by the name a skin has for it */

import type { Stage } from './scene';
import type { Skin } from './skin';

import { desktopStage } from './stages/desktop';
import { coverStage, polaroidStage, posterStage, typeStage } from './stages/flat';
import { metersStage, tunerStage } from './stages/meters';
import { pocketStage } from './stages/pocket';
import { rackStage } from './stages/rack';
import { discStage, globeStage, orbitStage } from './stages/round';
import { cassetteStage, reelStage } from './stages/tape';
import { vinylStage } from './stages/vinyl';

export const DRAWN: Readonly<Record<string, Stage>> = {
  cover: coverStage,
  poster: posterStage,
  polaroid: polaroidStage,
  vinyl: vinylStage,
  cassette: cassetteStage,
  reel: reelStage,
  disc: discStage,
  meters: metersStage,
  tuner: tunerStage,
  orbit: orbitStage,
  type: typeStage,
  globe: globeStage,
  desktop: desktopStage,
  pocket: pocketStage,
  rack: rackStage,
};

/** can this player show it? a skin file may be for a stage only the app has */
export const drawable = (s: Skin): boolean => s.stage in DRAWN;
