// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Following a build log.
 *
 * Byte offsets, not line numbers: the log is appended to while being read, so a
 * line cursor breaks the moment a partial line is flushed. The properties that
 * matter are that chunks accumulate in order, that a moved offset resets rather
 * than splicing two unrelated regions together, and that switching builds does
 * not leave the previous one's output on screen.
 */

import { renderHook, waitFor } from '@testing-library/react';
import type { ImageBuildLog } from '@cyberforge/shared-types';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

import { useBuildLog } from './use-image-builds';
import { api } from '@/lib/api-client';

function page(overrides: Partial<ImageBuildLog>): ImageBuildLog {
  return {
    build_id: 'b1',
    status: 'running',
    offset: 0,
    next_offset: 0,
    chunk: '',
    complete: false,
    ...overrides,
  };
}

beforeEach(() => vi.restoreAllMocks());
afterEach(() => vi.useRealTimers());

describe('useBuildLog', () => {
  it('accumulates chunks in order', async () => {
    vi.spyOn(api, 'get')
      .mockResolvedValueOnce(page({ offset: 0, next_offset: 6, chunk: 'Step 1' }))
      .mockResolvedValue(
        page({ offset: 6, next_offset: 13, chunk: '\nStep 2', complete: true, status: 'succeeded' }),
      );

    const { result } = renderHook(() => useBuildLog('b1'));

    await waitFor(() => expect(result.current.complete).toBe(true), { timeout: 4000 });
    expect(result.current.text).toBe('Step 1\nStep 2');
    expect(result.current.lines).toEqual(['Step 1', 'Step 2']);
  });

  it('requests the next offset rather than re-reading from zero', async () => {
    const get = vi
      .spyOn(api, 'get')
      .mockResolvedValueOnce(page({ offset: 0, next_offset: 4, chunk: 'abcd' }))
      .mockResolvedValue(page({ offset: 4, next_offset: 4, chunk: '', complete: true }));

    const { result } = renderHook(() => useBuildLog('b1'));

    await waitFor(() => expect(result.current.complete).toBe(true), { timeout: 4000 });
    expect(get).toHaveBeenLastCalledWith('/images/builds/b1/log', { offset: 4 });
  });

  it('resets when the server returns an unexpected offset', async () => {
    // A truncation or restart moves the offset backwards. Appending would
    // silently corrupt the log by splicing two unrelated regions.
    vi.spyOn(api, 'get')
      .mockResolvedValueOnce(page({ offset: 0, next_offset: 10, chunk: 'first line' }))
      .mockResolvedValue(
        page({ offset: 0, next_offset: 7, chunk: 'restart', complete: true }),
      );

    const { result } = renderHook(() => useBuildLog('b1'));

    await waitFor(() => expect(result.current.complete).toBe(true), { timeout: 4000 });
    expect(result.current.text).toBe('restart');
  });

  it('stops polling once the build is complete', async () => {
    const get = vi
      .spyOn(api, 'get')
      .mockResolvedValue(page({ chunk: 'done', next_offset: 4, complete: true }));

    const { result } = renderHook(() => useBuildLog('b1'));
    await waitFor(() => expect(result.current.complete).toBe(true), { timeout: 4000 });
    const callsWhenDone = get.mock.calls.length;

    await new Promise((resolve) => setTimeout(resolve, 1200));

    expect(get.mock.calls.length).toBe(callsWhenDone);
  });

  it('clears the previous build when the id changes', async () => {
    vi.spyOn(api, 'get').mockImplementation(async (path: string) =>
      path.includes('b1')
        ? page({ build_id: 'b1', chunk: 'from b1', next_offset: 7, complete: true })
        : page({ build_id: 'b2', chunk: 'from b2', next_offset: 7, complete: true }),
    );

    const { result, rerender } = renderHook(({ id }: { id: string }) => useBuildLog(id), {
      initialProps: { id: 'b1' },
    });
    await waitFor(() => expect(result.current.text).toBe('from b1'));

    rerender({ id: 'b2' });

    await waitFor(() => expect(result.current.text).toBe('from b2'));
    expect(result.current.text).not.toContain('from b1');
  });

  it('does nothing without a build id', () => {
    const get = vi.spyOn(api, 'get');

    const { result } = renderHook(() => useBuildLog(undefined));

    expect(get).not.toHaveBeenCalled();
    expect(result.current.lines).toEqual([]);
  });

  it('survives a failed poll and keeps what it had', async () => {
    // A toast per failed poll during a twenty-minute build would be unusable,
    // and dropping the accumulated log would be worse.
    vi.spyOn(api, 'get')
      .mockResolvedValueOnce(page({ offset: 0, next_offset: 4, chunk: 'kept' }))
      .mockRejectedValueOnce(new Error('network'))
      .mockResolvedValue(page({ offset: 4, next_offset: 4, chunk: '', complete: true }));

    const { result } = renderHook(() => useBuildLog('b1'));

    await waitFor(() => expect(result.current.complete).toBe(true), { timeout: 4000 });
    expect(result.current.text).toBe('kept');
  });
});
