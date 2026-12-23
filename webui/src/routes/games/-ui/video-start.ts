// A remote track signals SDP negotiation, not a decoded picture.
// noVideoReason: why nothing arrived, when the caller knows (the network never
// connected, #2852); the generic message otherwise.
export function videoStart(
  stream: MediaStream,
  update: (error: string | null, retry?: () => void) => void,
  noVideoReason?: () => string | null,
) {
  let element: HTMLVideoElement | null = null;
  let disposed = false,
    live = false,
    blocked = false;
  let bytes = 0,
    decoded = 0;
  let timer: number | undefined;
  function wait() {
    window.clearTimeout(timer);
    timer = window.setTimeout(() => {
      if (disposed || live || blocked) return;
      update(
        decoded
          ? 'The browser decoded video but did not display it. Try playing again or reload the player.'
          : bytes
            ? 'Video arrived but no frames decoded. Check H.264 support and the host encoder.'
            : (noVideoReason?.() ??
              'No video arrived in 15 seconds. Check the game host logs for core, ROM, BIOS or encoder errors and verify WebRTC connectivity.'),
        decoded ? play : undefined,
      );
    }, 15000);
  }
  function presented() {
    if (disposed || live) return;
    live = true;
    window.clearTimeout(timer);
    update(null);
  }
  function fallback() {
    if (element && !element.paused && element.videoWidth > 0 && element.readyState >= 2)
      presented();
  }
  function play() {
    if (!element || disposed || live) return;
    blocked = false;
    wait();
    void element
      .play()
      .then(() => {
        if (!element?.requestVideoFrameCallback) fallback();
      })
      .catch((error: unknown) => {
        if (disposed || live) return;
        blocked = true;
        update(
          error instanceof DOMException && error.name === 'NotAllowedError'
            ? 'Your browser blocked automatic playback. Select Play to start video and audio.'
            : 'The browser could not start video. Try playing again or check browser media permissions.',
          play,
        );
      });
  }
  return {
    wait,
    stats(received: number, frames: number) {
      bytes = received;
      decoded = frames;
    },
    presented,
    attach(video: HTMLVideoElement) {
      if (disposed || element || !stream.getVideoTracks().length) return;
      element = video;
      if (typeof video.requestVideoFrameCallback !== 'function') {
        video.addEventListener('playing', fallback);
        video.addEventListener('resize', fallback);
      }
      video.srcObject = stream;
      play();
    },
    /** keepPicture: the last frame stays up while a new connection is made */
    dispose(keepPicture = false) {
      disposed = true;
      window.clearTimeout(timer);
      element?.removeEventListener('playing', fallback);
      element?.removeEventListener('resize', fallback);
      if (!keepPicture && element?.srcObject === stream) element.srcObject = null;
    },
  };
}
