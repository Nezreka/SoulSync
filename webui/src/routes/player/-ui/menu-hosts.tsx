/** the windows a song's ⋯ menu opens. mounted by the player's shell, and by the
 *  manager's Social page, so an entry in that menu always has its window */

import { ContextMenuHost } from './context-menu';
import { ItemInfoHost } from './item-info';
import { AddToPlaylistHost } from './music/add-to-playlist';
import { PicardHost } from './music/picard-sheet';
import { AdventureHost } from './music/sonic-adventure';
import { PluginActionHost } from './plugins/action-sheet';
import { RateSheetHost } from './ratings/rate-sheet';
import { ShareLinkHost } from './share-link';
import { SendSheetHost } from './social/send-sheet';

export function MenuHosts() {
  return (
    <>
      <AddToPlaylistHost />
      <AdventureHost />
      <SendSheetHost />
      <ShareLinkHost />
      <PicardHost />
      <RateSheetHost />
      <PluginActionHost />
      <ContextMenuHost />
      <ItemInfoHost />
    </>
  );
}
