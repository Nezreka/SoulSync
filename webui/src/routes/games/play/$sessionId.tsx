import { createFileRoute } from '@tanstack/react-router';

import { GamesPlayPage } from '../-ui/play-page';

export const Route = createFileRoute('/games/play/$sessionId')({
  component: GamesPlayRoute,
});

function GamesPlayRoute() {
  const { sessionId } = Route.useParams();
  return <GamesPlayPage sessionId={sessionId} />;
}
