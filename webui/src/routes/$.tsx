import { createFileRoute } from '@tanstack/react-router';
import { useLayoutEffect } from 'react';

import { isVideoSidePath, SideTurnedOff } from '@/components/not-part-of-profile/side-turned-off';
import { PageFrame } from '@/components/page-header';
import { useSideOff } from '@/platform/features';
import { LegacyRouteController, useShellBridge } from '@/platform/shell/route-controllers';

export const Route = createFileRoute('/$')({
  component: LegacyFallbackRouteComponent,
});

function LegacyFallbackRouteComponent() {
  const { _splat } = Route.useParams();
  const pathname = `/${_splat}`;
  const videoOff = useSideOff('video');
  if (videoOff && isVideoSidePath(pathname)) return <VideoSideOff />;
  return <LegacyRouteController pathname={pathname} />;
}

// a link into the video side while it's off for the server (#2783): the
// music sidebar stays, and the page says so instead of going blank
function VideoSideOff() {
  const bridge = useShellBridge();
  useLayoutEffect(() => {
    bridge?.showReactHost('dashboard');
  }, [bridge]);
  return (
    <PageFrame>
      <SideTurnedOff side="video" />
    </PageFrame>
  );
}
