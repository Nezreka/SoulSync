/** somebody's profile page, on the manager */

import { createFileRoute, Link } from '@tanstack/react-router';
import { useEffect } from 'react';

import { PageFrame } from '@/components/page-header';
import { guardPageAccess } from '@/platform/shell/route-guard';

import type { SocialMedia } from './-social-page';

import { ManagerStage, managerStage } from '../player/-ui/manager-stage';
import { MenuHosts } from '../player/-ui/menu-hosts';
import { ProfilePage } from '../player/social/-profile-page';
import { onItsSide, socialMedia } from './-side';

export const Route = createFileRoute('/social/$handle')({
  validateSearch: (raw: Record<string, unknown>): { media?: SocialMedia } => {
    const media = socialMedia(raw.media);
    return media ? { media } : {};
  },
  beforeLoad: ({ context, search }) => {
    guardPageAccess(
      context.shell.bridge,
      'social',
      search.media ? `?media=${search.media}` : undefined,
    );
  },
  component: ProfileRoute,
});

function ProfileRoute() {
  const { handle } = Route.useParams();
  const { media } = Route.useSearch();
  const { shell } = Route.useRouteContext();
  useEffect(() => onItsSide(media), [media]);
  return (
    <PageFrame id="social-page" data-page-root="social">
      <Link to="/social" search={media ? { media } : {}} className="pgf-back">
        Social
      </Link>
      <ManagerStage stage={managerStage(media)} hosts={<MenuHosts />}>
        <ProfilePage key={handle} profileId={shell.profile?.profileId ?? 0} handle={handle} />
      </ManagerStage>
    </PageFrame>
  );
}
