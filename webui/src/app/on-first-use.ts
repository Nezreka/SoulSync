/**
 * the openers any page can call (window.openX) belong to big windows most
 * visits never open. each gets a stand-in that takes the call, fetches the
 * window's code and passes the call on.
 */

type Opener = (...args: unknown[]) => unknown;

const TRIES = 80;
const STEP_MS = 25;

const shell = () => window as unknown as Record<string, unknown>;

/** the real one takes its name when it mounts, some a render later */
async function realOne(name: string, standIn: Opener): Promise<Opener | null> {
  for (let i = 0; i < TRIES; i += 1) {
    const now = shell()[name];
    if (now !== standIn) return typeof now === 'function' ? (now as Opener) : null;
    await new Promise((done) => setTimeout(done, STEP_MS));
  }
  return null;
}

/** `bring` puts the real openers on window under these names */
export function onFirstUse(
  names: string[],
  bring: () => Promise<unknown>,
  onFail?: () => void,
): void {
  for (const name of names) {
    // a page may only ask whether it opened something: it will
    const standIn: Opener = (...args) => {
      void bring()
        .then(() => realOne(name, standIn))
        .then((open) => open?.(...args))
        .catch((error: unknown) => {
          console.error(`${name} could not be loaded`, error);
          onFail?.();
        });
      return true;
    };
    shell()[name] = standIn;
  }
}
