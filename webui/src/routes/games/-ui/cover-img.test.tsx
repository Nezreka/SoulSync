import { fireEvent, render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';

import { CoverImg } from './cover-img';

describe('a cover', () => {
  it('that will not load gives way to what stands in for it, until there is another', () => {
    const { rerender } = render(<CoverImg src="/a.jpg" alt="Zelda" fallback={<b>ZE</b>} />);
    fireEvent.error(screen.getByAltText('Zelda'));
    expect(screen.queryByAltText('Zelda')).toBeNull();
    expect(screen.getByText('ZE')).toBeTruthy();
    rerender(<CoverImg src="/b.jpg" alt="Zelda" fallback={<b>ZE</b>} />);
    expect(screen.getByAltText('Zelda').getAttribute('src')).toBe('/b.jpg');
    rerender(<CoverImg src={null} alt="Zelda" fallback={<b>ZE</b>} />);
    expect(screen.getByText('ZE')).toBeTruthy();
  });
});
