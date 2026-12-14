import { createFileRoute } from '@tanstack/react-router';

import { GamesToolsPage } from './-ui/tools-page';

export const Route = createFileRoute('/games/tools')({
  component: GamesToolsPage,
});
