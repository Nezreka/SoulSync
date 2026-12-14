import { createFileRoute } from '@tanstack/react-router';

import { GameDetailPage } from '../-ui/detail-page';

export const Route = createFileRoute('/games/library/$gameId')({
  component: GameDetailRoute,
});

function GameDetailRoute() {
  const { gameId } = Route.useParams();
  return <GameDetailPage gameId={Number(gameId)} />;
}
