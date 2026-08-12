// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * The global mutation error handler is a fallback, not an extra handler.
 *
 * TanStack Query runs `MutationCache.onError` *in addition to* a mutation's own
 * `onError`, so sixteen hooks that already toasted their failures produced two
 * stacked, differently-worded toasts — neither of which auto-dismisses. Two
 * components that render the failure inline (the exec console, the login form)
 * got a toast on top of that.
 *
 * These tests drive real mutations through a real QueryClient and count the
 * toasts, because the defect is about how many messages appear, not about what
 * any one layer does.
 */

import { MutationObserver } from '@tanstack/react-query';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { createQueryClient } from './query-client';
import { useToastStore } from './stores';

function toastCount(): number {
  return useToastStore.getState().toasts.filter((entry) => entry.level === 'error').length;
}

async function runFailingMutation(options: Record<string, unknown>): Promise<void> {
  const client = createQueryClient();
  const observer = new MutationObserver(client, {
    mutationFn: () => Promise.reject(new Error('boom')),
    ...options,
  });
  await observer.mutate().catch(() => undefined);
}

describe('mutation error toasts', () => {
  beforeEach(() => {
    useToastStore.setState({ toasts: [] });
  });

  it('reports a failure once when the mutation has no handler of its own', async () => {
    await runFailingMutation({});

    expect(toastCount()).toBe(1);
  });

  it('stays silent when the mutation declares its own onError', async () => {
    const own = vi.fn();

    await runFailingMutation({ onError: own });

    expect(own).toHaveBeenCalledTimes(1);
    expect(toastCount()).toBe(0);
  });

  it('stays silent when the caller renders the error inline', async () => {
    // `meta.silentError` exists because a per-call `mutate(vars, { onError })`
    // never reaches `mutation.options`, so the opt-out cannot be detected and
    // has to be declared.
    await runFailingMutation({ meta: { silentError: true } });

    expect(toastCount()).toBe(0);
  });
});
