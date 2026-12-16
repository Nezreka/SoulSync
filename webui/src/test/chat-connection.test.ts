import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { expect, it, vi } from 'vitest';

import { extractFunction } from './vanilla-extract';
const source = readFileSync(resolve(process.cwd(), 'static/chat.js'), 'utf8');
it('turns a failed network request into a recoverable send result without retrying', async () => {
  const fetcher = vi.fn().mockRejectedValue(new Error('offline'));
  const post = new Function('fetch', `${extractFunction('postJSON', source)};return postJSON;`)(
    fetcher,
  );
  const result = await post('/api/chat/conversations/peer', { message: 'draft' });
  expect(result.ok).toBe(false);
  expect(result.body.error).toContain('not confirmed');
  expect(fetcher).toHaveBeenCalledOnce();
});
// (the second check here held chat.js's send(), which put a failed draft back
// in the box: it left with chat.js's page code. the React page keeps a failed
// send on screen as a failed line with "send again" instead, pinned in
// src/routes/chat/-ui/chat-page.test.tsx "a failed send stays on screen")
