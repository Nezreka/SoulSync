/**
 * PlayStation 5 / 4 touchpad coordinate mapping (1920 x 942) and DataChannel
 * message helpers for video pointer input and touchpad click button.
 */

export const PS5_TOUCHPAD_WIDTH = 1920;
export const PS5_TOUCHPAD_HEIGHT = 942;

export type TouchpadAction = 'down' | 'move' | 'up' | 'cancel' | 'click';

export interface TouchpadEventPayload {
  type: 'touchpad';
  action: TouchpadAction;
  pointer_id: number;
  x: number;
  y: number;
  pressed?: boolean;
}

export interface ElementRectLike {
  left: number;
  top: number;
  width: number;
  height: number;
}

/**
 * Map a pointer event position inside a `<video>` element (handling `object-fit: contain`
 * letterbox/pillarbox margins when `videoWidth`/`videoHeight` are known) onto the
 * DualSense / DualShock 4 touchpad coordinate grid `[0..1920] x [0..942]`.
 */
export function mapPointerToTouchpad(
  clientX: number,
  clientY: number,
  rect: ElementRectLike,
  videoWidth = 0,
  videoHeight = 0,
): { x: number; y: number } {
  if (rect.width <= 0 || rect.height <= 0) {
    return { x: Math.round(PS5_TOUCHPAD_WIDTH / 2), y: Math.round(PS5_TOUCHPAD_HEIGHT / 2) };
  }

  let contentLeft = rect.left;
  let contentTop = rect.top;
  let contentWidth = rect.width;
  let contentHeight = rect.height;

  if (videoWidth > 0 && videoHeight > 0) {
    const videoAspect = videoWidth / videoHeight;
    const boxAspect = rect.width / rect.height;
    if (boxAspect > videoAspect) {
      // Pillarboxed (black bars left & right)
      contentWidth = rect.height * videoAspect;
      contentLeft = rect.left + (rect.width - contentWidth) / 2;
    } else if (boxAspect < videoAspect) {
      // Letterboxed (black bars top & bottom)
      contentHeight = rect.width / videoAspect;
      contentTop = rect.top + (rect.height - contentHeight) / 2;
    }
  }

  const nx = Math.max(0, Math.min(1, (clientX - contentLeft) / contentWidth));
  const ny = Math.max(0, Math.min(1, (clientY - contentTop) / contentHeight));
  return {
    x: Math.round(nx * PS5_TOUCHPAD_WIDTH),
    y: Math.round(ny * PS5_TOUCHPAD_HEIGHT),
  };
}

export function buildTouchpadPointerMessage(
  action: 'down' | 'move' | 'up' | 'cancel',
  pointerId: number,
  x: number,
  y: number,
): TouchpadEventPayload {
  return {
    type: 'touchpad',
    action,
    pointer_id: pointerId,
    x: Math.max(0, Math.min(PS5_TOUCHPAD_WIDTH, Math.round(x))),
    y: Math.max(0, Math.min(PS5_TOUCHPAD_HEIGHT, Math.round(y))),
  };
}

export function buildTouchpadClickMessage(pressed: boolean): TouchpadEventPayload {
  return {
    type: 'touchpad',
    action: 'click',
    pointer_id: 0,
    x: Math.round(PS5_TOUCHPAD_WIDTH / 2),
    y: Math.round(PS5_TOUCHPAD_HEIGHT / 2),
    pressed,
  };
}
