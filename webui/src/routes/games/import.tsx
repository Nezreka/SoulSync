import { createFileRoute } from '@tanstack/react-router';

import { GamesImportPage } from './-ui/import-page';

export const Route = createFileRoute('/games/import')({
  component: GamesImportPage,
});
