// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/** Trailing-edge debounce for a value. */

import { useEffect, useState } from 'react';

/**
 * The value, settled after `delay` ms of no change.
 *
 * Used to keep a search box responsive without issuing one request per
 * keystroke. Trailing edge only: the caller wants the final value, and firing
 * on the leading edge would send a request for the first character typed.
 */
export function useDebounced<T>(value: T, delay = 250): T {
  const [settled, setSettled] = useState(value);

  useEffect(() => {
    const timer = setTimeout(() => setSettled(value), delay);
    return () => clearTimeout(timer);
  }, [value, delay]);

  return settled;
}
