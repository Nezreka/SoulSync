/** a profile page in the player (-profile-page.tsx) */

import { createFileRoute, useRouteContext } from '@tanstack/react-router';

import { ProfilePage } from './-profile-page';

export const Route = createFileRoute('/player/social/$handle')({
  component: FriendProfilePage,
});

function FriendProfilePage() {
  const { shell } = useRouteContext({ from: '/player' });
  const { handle } = Route.useParams();
  return <ProfilePage profileId={shell.profile?.profileId ?? 0} handle={handle} />;
}
