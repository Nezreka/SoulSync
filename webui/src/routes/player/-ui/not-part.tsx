import { Button } from '@/components/form';
import { SIDE_LABELS, type SideId, openFeaturePicker, useSideOff } from '@/platform/features';
import { useMyPermissions } from '@/platform/shell/my-permissions';

import { Empty, PageTitle } from './kit';

/** the side a section belongs to, by its name: movies, tv, youtube and home
 *  videos are the video side */
function sideOf(what: string): SideId | null {
  const w = what.toLowerCase();
  if (/game/.test(w)) return 'games';
  if (/audiobook/.test(w)) return 'audiobooks';
  if (/podcast/.test(w)) return 'podcasts';
  if (/music/.test(w)) return 'music';
  if (/movie|tv|show|youtube|video/.test(w)) return 'video';
  return null;
}

/** a section this profile has no access to: say so plainly, never an error.
 *  a side off for the whole server says that instead (#2783) */
export function NotPartOfProfile({ what, single }: { what: string; single?: boolean }) {
  const side = sideOf(what);
  const off = useSideOff(side);
  const { isAdmin } = useMyPermissions();
  if (off && side) {
    return (
      <>
        <PageTitle>{what}</PageTitle>
        <Empty title={`${SIDE_LABELS[side]} is turned off on this server`}>
          {isAdmin
            ? 'It was turned off for everyone. Turn it back on and everything comes back as it was.'
            : 'An admin turned it off for everyone. Everything comes back as it was when it’s turned on again.'}
          {isAdmin ? (
            <p>
              <Button variant="primary" onClick={() => openFeaturePicker()}>
                Turn it back on
              </Button>
            </p>
          ) : null}
        </Empty>
      </>
    );
  }
  return (
    <>
      <PageTitle>{what}</PageTitle>
      <Empty title={`${what} ${single ? "isn't" : "aren't"} part of your profile`}>
        Ask whoever runs this SoulSync to turn {what.toLowerCase()} on for you.
      </Empty>
    </>
  );
}

/** a detail page whose item is gone, hidden, or never was */
export function NotFound({ what }: { what: string }) {
  return (
    <>
      <PageTitle>{what} not found</PageTitle>
      <Empty title="This isn't in your library">
        It may have been removed, or it isn't part of your profile.
      </Empty>
    </>
  );
}
