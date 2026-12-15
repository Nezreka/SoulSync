import { createFileRoute } from '@tanstack/react-router';

import { GamesLibraryPage } from '../-ui/library-page';

export const Route = createFileRoute('/games/library/')({
  component: GamesLibraryPage,
});
