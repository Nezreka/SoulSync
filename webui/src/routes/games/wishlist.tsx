import { createFileRoute } from '@tanstack/react-router';

import { GamesWishlistPage } from './-ui/wishlist-page';

export const Route = createFileRoute('/games/wishlist')({
  component: GamesWishlistPage,
});
