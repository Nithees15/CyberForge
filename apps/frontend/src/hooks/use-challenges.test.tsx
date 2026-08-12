// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * The flag-submission verdict.
 *
 * Mirrors the server's three outcomes, and — like the server — the failure path
 * says nothing about how close a wrong answer was.
 */

import { renderHook, waitFor } from '@testing-library/react';
import { QueryClient, QueryClientProvider } from '@tanstack/react-query';
import type { ReactNode } from 'react';
import { beforeEach, describe, expect, it, vi } from 'vitest';

import { api } from '@/lib/api-client';
import { toast } from '@/lib/stores';
import { useSubmitFlag } from './use-challenges';

function wrapper() {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  );
}

beforeEach(() => vi.restoreAllMocks());

describe('useSubmitFlag', () => {
  it('celebrates a correct new solve', async () => {
    const success = vi.spyOn(toast, 'success');
    vi.spyOn(api, 'post').mockResolvedValue({
      correct: true,
      already_solved: false,
      points_awarded: 200,
      attempts_used: 1,
      attempts_remaining: null,
      detail: 'Correct.',
    });

    const { result } = renderHook(() => useSubmitFlag('c1'), { wrapper: wrapper() });
    result.current.mutate('CYBERFORGE{x}');

    await waitFor(() => expect(success).toHaveBeenCalled());
    expect(success.mock.calls[0]?.[1]).toContain('200');
  });

  it('reports a wrong answer without saying how close', async () => {
    const warning = vi.spyOn(toast, 'warning');
    vi.spyOn(api, 'post').mockResolvedValue({
      correct: false,
      already_solved: false,
      points_awarded: 0,
      attempts_used: 2,
      attempts_remaining: 3,
      detail: 'That is not the flag.',
    });

    const { result } = renderHook(() => useSubmitFlag('c1'), { wrapper: wrapper() });
    result.current.mutate('nope');

    await waitFor(() => expect(warning).toHaveBeenCalled());
    // No "close" / "nearly" language — that would be a side channel.
    expect(String(warning.mock.calls[0]?.[1]).toLowerCase()).not.toContain('close');
  });

  it('notes an already-solved challenge distinctly', async () => {
    const info = vi.spyOn(toast, 'info');
    vi.spyOn(api, 'post').mockResolvedValue({
      correct: true,
      already_solved: true,
      points_awarded: 200,
      attempts_used: 1,
      attempts_remaining: null,
      detail: 'You have already solved this challenge.',
    });

    const { result } = renderHook(() => useSubmitFlag('c1'), { wrapper: wrapper() });
    result.current.mutate('CYBERFORGE{x}');

    await waitFor(() => expect(info).toHaveBeenCalled());
  });
});
