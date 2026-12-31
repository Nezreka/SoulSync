import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { useRef } from 'react';
import { afterEach, describe, expect, it, vi } from 'vitest';

import { useSpatialNav } from './use-spatial-nav';

const back = vi.hoisted(() => vi.fn());
vi.mock('@tanstack/react-router', async (original) => ({
  ...(await original<object>()),
  useRouter: () => ({ history: { back }, subscribe: () => () => {} }),
}));

function Page({ open }: { open: boolean }) {
  const root = useRef<HTMLDivElement>(null);
  useSpatialNav(root);
  return (
    <div ref={root}>
      <button type="button">a program</button>
      {open ? <section data-takes-back>its details</section> : null}
    </div>
  );
}

afterEach(() => {
  cleanup();
  back.mockReset();
  window.history.replaceState(null, '', '/');
});

describe('back in the player', () => {
  it.each(['Escape', 'GoBack'])('%s leaves the page only when nothing is open in it', (key) => {
    window.history.replaceState(null, '', '/player/guide');
    const { rerender } = render(<Page open />);
    fireEvent.keyDown(screen.getByRole('button'), { key });
    expect(back).not.toHaveBeenCalled();
    rerender(<Page open={false} />);
    fireEvent.keyDown(screen.getByRole('button'), { key });
    expect(back).toHaveBeenCalledTimes(1);
  });
});
