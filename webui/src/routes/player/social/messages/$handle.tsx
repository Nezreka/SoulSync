/** what you and one friend wrote to each other, in the player */

import { createFileRoute } from '@tanstack/react-router';

import { PlayerSocial } from '../-player-social';

export const Route = createFileRoute('/player/social/messages/$handle')({
  component: ConversationPage,
});

function ConversationPage() {
  return <PlayerSocial tab="messages" handle={Route.useParams().handle} />;
}
