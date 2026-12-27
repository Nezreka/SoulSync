type IOSNavigator = Pick<Navigator, 'userAgent' | 'platform' | 'maxTouchPoints'> & {
  audioSession?: { type: string };
};

/** what the page does with sound, told to safari. not every version has it, and
 *  one may refuse: everything still plays then */
function say(nav: { audioSession?: { type: string } }, type: string, from?: string) {
  try {
    if (nav.audioSession && (!from || nav.audioSession.type === from)) nav.audioSession.type = type;
  } catch {
    /* refused */
  }
}

/** an iphone or ipad is told this page plays music, so it goes on with the
 *  screen locked. false: it's neither */
export function configureIOSAudioSession(nav: IOSNavigator): boolean {
  const ios =
    /iPad|iPhone|iPod/.test(nav.userAgent) ||
    // an ipad says it's a mac, but no mac has a touch screen
    (nav.platform === 'MacIntel' && nav.maxTouchPoints > 1);
  if (!ios) return false;
  say(nav, 'playback');
  return true;
}

/** a page that only plays sound isn't given the microphone: call this before
 *  asking for it. the next song that starts says 'playback' again */
export function letTheMicrophoneIn(nav: Navigator) {
  say(nav as Navigator & { audioSession?: { type: string } }, 'auto', 'playback');
}
