/** shows the rules when something that's about to be shared needs a yes first
 *  (-lib/rules.ts). once per person, so the sheet is only loaded then */

import { lazy, Suspense } from 'react';

import { useRulesAsked } from '../-lib/rules';

const RulesSheet = lazy(() => import('./rules-sheet'));

export function RulesHost() {
  return useRulesAsked() ? (
    <Suspense fallback={null}>
      <RulesSheet />
    </Suspense>
  ) : null;
}
