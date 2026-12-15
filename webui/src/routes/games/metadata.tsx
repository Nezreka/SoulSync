import { createFileRoute } from '@tanstack/react-router';

import { GamesMetadataPage } from './-ui/metadata-page';

export const Route = createFileRoute('/games/metadata')({
  component: GamesMetadataPage,
});
