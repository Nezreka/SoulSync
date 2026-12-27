/**
 * The prompts sit on DialogFrame, so Escape cancels them like the Cancel
 * button does, and the witness-me gate opens with its input focused.
 */

import { fireEvent, render, screen, waitFor } from '@testing-library/react';
import { useState } from 'react';
import { describe, expect, it } from 'vitest';

import { useFindingPrompts } from './finding-prompts';

function Harness({
  open,
}: {
  open: (prompts: ReturnType<typeof useFindingPrompts>) => Promise<unknown>;
}) {
  const prompts = useFindingPrompts();
  const [result, setResult] = useState('pending');
  return (
    <div>
      <button onClick={() => void open(prompts).then((value) => setResult(String(value)))}>
        open
      </button>
      <span data-testid="result">{result}</span>
      {prompts.promptNode}
    </div>
  );
}

describe('finding prompts', () => {
  it('Escape cancels an action prompt', async () => {
    render(<Harness open={(p) => p.promptOrphan()} />);
    fireEvent.click(screen.getByText('open'));
    expect(screen.getByRole('dialog', { name: 'Orphan File Action' })).toBeInTheDocument();

    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.getByTestId('result').textContent).toBe('null'));
    expect(screen.queryByRole('dialog')).toBeNull();
  });

  it('an orphan can be added where it is (#2794)', async () => {
    render(<Harness open={(p) => p.promptOrphan()} />);
    fireEvent.click(screen.getByText('open'));
    const dialog = screen.getByRole('dialog', { name: 'Orphan File Action' });
    expect(dialog.textContent).toContain('nothing written');
    fireEvent.click(screen.getByRole('button', { name: 'Add where it is' }));
    await waitFor(() => expect(screen.getByTestId('result').textContent).toBe('index'));
  });

  it('a group re-tag offers to fill, and replacing is the quieter second choice', async () => {
    render(<Harness open={(p) => p.promptRetag(83574, 0, true, 83533)} />);
    fireEvent.click(screen.getByText('open'));
    const dialog = screen.getByRole('dialog', { name: 'Apply Tags (83,574)' });
    // says what a bulk run does and does not do before anything is pressed
    expect(dialog.textContent).toContain('fills the tags that are blank');
    expect(dialog.textContent).toContain('left as it is');
    expect(dialog.textContent).toContain('can be undone');
    // only the ones with a blank tag (#3085)
    fireEvent.click(screen.getByRole('button', { name: 'Fill blank tags (41)' }));
    await waitFor(() => expect(screen.getByTestId('result').textContent).toBe('safe'));
  });

  it('a group with no blank tag anywhere has nothing to fill (#3085)', () => {
    render(<Harness open={(p) => p.promptRetag(306, 0, true, 306)} />);
    fireEvent.click(screen.getByText('open'));
    expect(screen.queryByRole('button', { name: /Fill blank tags/ })).toBeNull();
    expect(screen.getByRole('button', { name: /Also replace/ })).toBeInTheDocument();
  });

  it('replacing in bulk is its own answer, never the default', async () => {
    render(<Harness open={(p) => p.promptRetag(40, 0, true)} />);
    fireEvent.click(screen.getByText('open'));
    fireEvent.click(screen.getByRole('button', { name: 'Also replace tags that differ…' }));
    await waitFor(() =>
      expect(screen.getByTestId('result').textContent).toBe('replace_differences'),
    );
  });

  it('one finding keeps the question it always had', async () => {
    render(<Harness open={(p) => p.promptRetag(1, 1)} />);
    fireEvent.click(screen.getByText('open'));
    expect(screen.queryByRole('button', { name: /Fill blank tags/ })).toBeNull();
    expect(screen.getByRole('button', { name: /Keep My Edits/ })).toBeInTheDocument();
  });

  it('the witness-me gate focuses its input and Escape answers no', async () => {
    render(<Harness open={(p) => p.promptWitnessMe(5000)} />);
    fireEvent.click(screen.getByText('open'));
    const input = document.getElementById('witness-me-input');
    await waitFor(() => expect(document.activeElement).toBe(input));

    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => expect(screen.getByTestId('result').textContent).toBe('false'));
  });

  const typed = {
    title: 'Delete Heat?',
    message: 'The whole title is deleted.',
    phrase: 'Heat',
    confirmText: 'Delete Title',
  };

  it('type-to-confirm stays locked until the phrase is typed, then returns it', async () => {
    render(<Harness open={(p) => p.promptTypeToConfirm(typed)} />);
    fireEvent.click(screen.getByText('open'));
    const input = document.getElementById('type-to-confirm-input') as HTMLInputElement;
    const confirm = document.getElementById('type-to-confirm-confirm') as HTMLButtonElement;
    await waitFor(() => expect(document.activeElement).toBe(input));
    expect(confirm.disabled).toBe(true);

    fireEvent.change(input, { target: { value: 'heat' } }); // case matters, like Delete Title
    expect(confirm.disabled).toBe(true);
    fireEvent.change(input, { target: { value: 'Heat ' } });
    expect(confirm.disabled).toBe(false);
    fireEvent.click(confirm);
    await waitFor(() => expect(screen.getByTestId('result').textContent).toBe('Heat '));
  });

  it('type-to-confirm cancels to null', async () => {
    render(<Harness open={(p) => p.promptTypeToConfirm(typed)} />);
    fireEvent.click(screen.getByText('open'));
    fireEvent.click(document.getElementById('type-to-confirm-cancel') as HTMLElement);
    await waitFor(() => expect(screen.getByTestId('result').textContent).toBe('null'));
  });
});
