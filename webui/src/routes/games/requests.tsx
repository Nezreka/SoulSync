import { createFileRoute } from '@tanstack/react-router';

import { requestSearchSchema } from '../requests/-requests.types';
import { RequestsPage } from '../requests/-ui/requests-page';

/** the games side's requests: game asks from profiles that ask first */
function GameRequestsPage() {
  return <RequestsPage only="game" />;
}

export const Route = createFileRoute('/games/requests')({
  validateSearch: requestSearchSchema,
  component: GameRequestsPage,
});
