import { useState } from 'react';

import { captureAxis, saveStick } from '../../games/-ui/right-stick';
import { styles as k } from './kit';

export function StickCalibration({ index }: { index: number }) {
  const [rest, setRest] = useState<number[] | null>(null);
  const [x, setX] = useState<ReturnType<typeof captureAxis>>(null);
  const [message, setMessage] = useState('');

  function capture(reset = false) {
    const pad = navigator.getGamepads()[index];
    if (!pad?.connected) return;
    setMessage('');
    if (!reset && !rest) {
      setRest([...pad.axes]);
      return;
    }
    if (!reset && rest) {
      const axis = captureAxis(rest, pad.axes, x?.index);
      if (!axis) {
        setMessage(
          'No clear movement detected. Hold the stick fully in the indicated direction and try again.',
        );
        return;
      }
      if (!x) {
        setX(axis);
        return;
      }
      setMessage(
        saveStick(pad, { x, y: axis }) ? 'Saved on this browser.' : 'Applied for this tab only.',
      );
    } else {
      setMessage(saveStick(pad, null) ? 'Browser defaults restored.' : 'Reset for this tab only.');
    }
    setRest(null);
    setX(null);
  }

  return (
    <div>
      <div>
        {!rest
          ? 'Center both sticks before calibrating.'
          : x
            ? 'Hold the right stick straight down and click Capture down.'
            : 'Hold the right stick fully to the right and click Capture right.'}
      </div>
      <button type="button" className={k.btn} data-nav onClick={() => capture()}>
        {!rest ? 'Calibrate right stick' : x ? 'Capture down' : 'Capture right'}
      </button>{' '}
      <button type="button" className={k.btn} data-nav onClick={() => capture(true)}>
        Reset right stick
      </button>
      <div role="status">{message}</div>
    </div>
  );
}
