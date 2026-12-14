import { createFileRoute } from '@tanstack/react-router';

import { GameTitlePage } from './-ui/title-page';

export const Route = createFileRoute('/games/$system/$titleId')({
  component: GameTitleRoute,
});

function GameTitleRoute() {
  const { system, titleId } = Route.useParams();
  return <GameTitlePage system={system} titleId={titleId} />;
}
