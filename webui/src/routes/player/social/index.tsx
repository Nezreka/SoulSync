/**
 * friends, on this server and on others (metasync): what they're playing,
 * requests, finding somebody, messages, and your own profile. nothing is
 * shared until you make one and switch it on.
 */

import { createFileRoute } from '@tanstack/react-router';

import { PlayerSocial } from './-player-social';

export const Route = createFileRoute('/player/social/')({
  // your own page links back to the form, a conversation to the list
  validateSearch: (raw: Record<string, unknown>): { tab?: 'messages' | 'profile' } =>
    raw.tab === 'profile' || raw.tab === 'messages' ? { tab: raw.tab } : {},
  component: SocialPage,
});

function SocialPage() {
  return <PlayerSocial tab={Route.useSearch().tab} />;
}
