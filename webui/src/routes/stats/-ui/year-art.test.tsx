/**
 * #2483: a picture that fails to load becomes its fallback, not a broken-image
 * box (Safari draws a "?" square), and a new url gets its own chance.
 */
import { fireEvent, render } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { ArtOr } from './year-art';

describe('ArtOr', () => {
  it('shows the picture, then its fallback once it fails to load', () => {
    const { container, rerender } = render(
      <ArtOr src="/art/a.jpg" alt="A" fallback={<span data-testid="fb">A</span>} />,
    );
    const img = container.querySelector('img');
    expect(img?.getAttribute('src')).toBe('/art/a.jpg');
    fireEvent.error(img!);
    expect(container.querySelector('img')).toBeNull();
    expect(container.querySelector('[data-testid="fb"]')?.textContent).toBe('A');
    // a different picture is tried again
    rerender(<ArtOr src="/art/b.jpg" alt="B" fallback={<span data-testid="fb">B</span>} />);
    expect(container.querySelector('img')?.getAttribute('src')).toBe('/art/b.jpg');
  });

  it('shows the fallback when there is no picture at all', () => {
    const { container } = render(<ArtOr src={null} fallback={<span>♪</span>} />);
    expect(container.querySelector('img')).toBeNull();
    expect(container.textContent).toBe('♪');
  });

  it('can fall back to nothing, for decoration', () => {
    const { container } = render(<ArtOr src="/x.jpg" fallback={null} />);
    fireEvent.error(container.querySelector('img')!);
    expect(container.innerHTML).toBe('');
  });
});
