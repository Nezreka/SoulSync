/**
 * downloads and page navigations that need "confirm it's you" first
 * (src/shell/step-up.ts installs window.SoulSyncStepUp). fetch calls are
 * covered by the shell's fetch wrapper; a link the browser follows isn't,
 * so these ask before going.
 *
 * a call through apiClient gives up after ten seconds, and the wrapper asks
 * inside the call: someone slower with a password was told it timed out. one
 * a person makes by hand asks first, with confirmIdentity.
 */

type StepUp = { ensure: () => Promise<boolean> };

function stepUp(): StepUp | undefined {
  return (window as unknown as { SoulSyncStepUp?: StepUp }).SoulSyncStepUp;
}

/** true once this browser may do it: asks when it has to, false when they cancel */
export async function confirmIdentity(): Promise<boolean> {
  const s = stepUp();
  return s ? s.ensure() : true;
}

/** confirm it's you (when this browser has to), then go to the address */
export async function confirmThenGo(
  href: string,
  go: (href: string) => void = (h) => window.location.assign(h),
) {
  const ok = await confirmIdentity();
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
