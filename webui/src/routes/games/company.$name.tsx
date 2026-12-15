import { createFileRoute } from '@tanstack/react-router';

import { GameCompanyPage } from './-ui/company-page';

export const Route = createFileRoute('/games/company/$name')({
  component: GameCompanyRoute,
});

function GameCompanyRoute() {
  const { name } = Route.useParams();
  return <GameCompanyPage name={name} />;
}
