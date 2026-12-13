import { createFileRoute } from '@tanstack/react-router';

import { GamesWatchPage } from '../-ui/watch-page';

export const Route = createFileRoute('/games/watch/$sessionId')({
  component: GamesWatchRoute,
});

function GamesWatchRoute() {
  const { sessionId } = Route.useParams();
  return <GamesWatchPage sessionId={sessionId} />;
}
