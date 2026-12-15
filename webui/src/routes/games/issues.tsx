import { createFileRoute } from '@tanstack/react-router';

import { issueSearchSchema } from '../issues/-issues.types';
import { IssuesPage } from '../issues/-ui/issues-page';

/** the games side's issues: problems people reported with games */
function GameIssuesPage() {
  return <IssuesPage side="games" />;
}

export const Route = createFileRoute('/games/issues')({
  validateSearch: issueSearchSchema,
  component: GameIssuesPage,
});
