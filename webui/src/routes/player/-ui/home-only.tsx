/**
 * Something that is about you and a title here: rating it, commenting,
 * downloading it, your watchlist. At a friend's place it isn't shown: their
 * titles aren't yours to rate or keep.
 */

import type { ComponentType } from 'react';

import { currentPlace } from '@/platform/place';

export function homeOnly<P extends object>(Part: ComponentType<P>) {
  return function HomeOnly(props: P) {
    return currentPlace() ? null : <Part {...props} />;
  };
}
