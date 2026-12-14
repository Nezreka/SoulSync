import { createFileRoute } from '@tanstack/react-router';

import { GamesWatchlistPage } from './-ui/watchlist-page';

export const Route = createFileRoute('/games/watchlist')({
  component: GamesWatchlistPage,
});
