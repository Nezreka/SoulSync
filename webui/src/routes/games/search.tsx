import { createFileRoute } from '@tanstack/react-router';

import { GamesSearchPage } from './-ui/search-page';

export const Route = createFileRoute('/games/search')({
  component: GamesSearchPage,
});
