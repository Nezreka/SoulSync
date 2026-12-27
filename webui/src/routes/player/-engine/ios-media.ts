/** WebKit's audio session is separate from the Media Session API. */
type IOSNavigator = Pick<Navigator, 'userAgent' | 'platform' | 'maxTouchPoints'> & {
  audioSession?: { type: string };
};

export function configureIOSAudioSession(nav: IOSNavigator): boolean {
  const ios =
    /iPad|iPhone|iPod/.test(nav.userAgent) ||
    (nav.platform === 'MacIntel' && nav.maxTouchPoints > 1);
  if (!ios) return false;

  // Safari may expose this API only on some versions or reject the setting.
  // Playback and the media controls should still work in that case.
  try {
    if (nav.audioSession) nav.audioSession.type = 'playback';
  } catch {
    /* unsupported audio session type */
  }
  return true;
}
