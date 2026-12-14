import { createFileRoute } from '@tanstack/react-router';

import { GamesDashboardPage } from './-ui/dashboard-page';

export const Route = createFileRoute('/games/')({
  component: GamesDashboardPage,
});
