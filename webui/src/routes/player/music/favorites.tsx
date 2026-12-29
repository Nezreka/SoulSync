/** favorites are a tab of the Music page; this address opens it */

import { createFileRoute, redirect } from '@tanstack/react-router';

export const Route = createFileRoute('/player/music/favorites')({
  beforeLoad: () => {
    throw redirect({ to: '/player/music', search: { tab: 'favorites' }, replace: true });
  },
});
