import type { ReactNode } from 'react';

import { Suspense, useState } from 'react';

/**
 * a drawer or a window whose code comes the first time it's shown
 * (React.lazy inside). it stays after that, so it can close its own way.
 */
export function FirstShown({ when, children }: { when: boolean; children: ReactNode }) {
  const [seen, setSeen] = useState(when);
  if (when && !seen) setSeen(true);
  return seen ? <Suspense fallback={null}>{children}</Suspense> : null;
}
