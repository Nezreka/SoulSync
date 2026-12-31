/**
 * The approval card loads as its own chunk when a downloads page draws it,
 * so it adds nothing to the first load (scripts/bundle-budget.mjs). The card
 * draws nothing until its setting arrives anyway, so loading its code at the
 * same time changes nothing on screen.
 */

import { type ComponentProps, lazy, Suspense } from 'react';

const Card = lazy(() => import('./approval-card').then((m) => ({ default: m.ApprovalCard })));

export function ApprovalCard(props: ComponentProps<typeof Card>) {
  return (
    <Suspense fallback={null}>
      <Card {...props} />
    </Suspense>
  );
}
