import { createFileRoute, Navigate } from '@tanstack/react-router';

export const Route = createFileRoute('/games/settings')({
  component: GamesSettingsRedirectRoute,
});

/** Games settings live inside SoulSync's shared /settings page (?media=games). */
function GamesSettingsRedirectRoute() {
  return (
    <Navigate
      to="/settings"
      search={{ media: 'games', tab: 'connections', view: 'games' }}
      replace
    />
  );
}
