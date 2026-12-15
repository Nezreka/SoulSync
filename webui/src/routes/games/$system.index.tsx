import { createFileRoute } from '@tanstack/react-router';

import { GameConsolePage } from './-ui/console-page';

export const Route = createFileRoute('/games/$system/')({
  component: GameConsoleRoute,
});

function GameConsoleRoute() {
  const { system } = Route.useParams();
  return <GameConsolePage system={system} />;
}
