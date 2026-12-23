import { createFileRoute } from '@tanstack/react-router';

import { guardPageAccess } from '@/platform/shell/route-guard';

import { WishlistPage } from './-ui/wishlist-page';
import { isVideoMedia } from './-video.types';
import {
  wishlistArtistPhotosQueryOptions,
  wishlistCycleQueryOptions,
  wishlistStatsQueryOptions,
  wishlistTrackPagesQueryOptions,
} from './-wishlist.api';
import { wishlistSearchSchema } from './-wishlist.types';

export const Route = createFileRoute('/wishlist')({
  validateSearch: wishlistSearchSchema,
  beforeLoad: ({ context, search }) => {
    // the video tabs are the video side's wishlist: the shell asks for the
    // video-wishlist permission (and the video side) instead of the music one.
    guardPageAccess(context.shell.bridge, 'wishlist', `?media=${search.media}`);
  },
  loaderDeps: ({ search }) => ({ media: search.media }),
  loader: ({ context, deps }) => {
    // the video tabs fetch their own; warming the music lists would be waste.
    if (isVideoMedia(deps.media)) return;
    const { profile } = context.shell;
    const { queryClient } = context;
    // the audiobook tab reads its own list (#2603): it must never wait on the
    // music stats, which can take a minute on a big wishlist.
    // nothing here is awaited (#2649): the page has its own loading, failed
    // and empty screens, and waiting here for the stats and both track lists
    // kept a big wishlist on the old page for a minute or more before
    // anything drew. this only starts the reads the first paint wants; the
    // page's queries pick the same reads up, never a second copy
    void queryClient.prefetchInfiniteQuery(
      wishlistTrackPagesQueryOptions(profile.profileId, 'albums'),
    );
    void queryClient.prefetchInfiniteQuery(
      wishlistTrackPagesQueryOptions(profile.profileId, 'singles'),
    );
    if (deps.media === 'audiobooks') return;
    void queryClient.prefetchQuery(wishlistStatsQueryOptions(profile.profileId));
    void queryClient.prefetchQuery(wishlistCycleQueryOptions(profile.profileId));
    void queryClient.prefetchQuery(wishlistArtistPhotosQueryOptions(profile.profileId));
  },
  component: WishlistPage,
});
