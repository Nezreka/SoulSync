/**
 * downloads and page navigations that need "confirm it's you" first
 * (src/shell/step-up.ts installs window.SoulSyncStepUp). fetch calls are
 * covered by the shell's fetch wrapper; a link the browser follows isn't,
 * so these ask before going.
 */

type StepUp = { ensure: () => Promise<boolean> };

function stepUp(): StepUp | undefined {
  return (window as unknown as { SoulSyncStepUp?: StepUp }).SoulSyncStepUp;
}

/** confirm it's you (when this browser has to), then go to the address */
export async function confirmThenGo(
  href: string,
  go: (href: string) => void = (h) => window.location.assign(h),
) {
  const s = stepUp();
  const ok = s ? await s.ensure() : true;
  if (ok) go(href);
  return ok;
}

/** onClick for an <a href> download that needs a fresh confirm */
export function confirmThenFollow(event: {
  currentTarget: HTMLAnchorElement;
  preventDefault: () => void;
}) {
  const href = event.currentTarget.href;
  event.preventDefault();
  void confirmThenGo(href);
}
