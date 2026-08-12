// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

import { describe, expect, it } from 'vitest';

import { cn, formatBytes, formatDuration, formatPercent, humanize, stableHue, truncate } from './utils';

describe('cn', () => {
  it('merges class names', () => {
    expect(cn('a', 'b')).toBe('a b');
  });

  it('resolves conflicting Tailwind utilities with last-wins', () => {
    // Without twMerge, both classes survive and CSS order decides — which makes
    // a component prop override unreliable.
    expect(cn('px-2', 'px-4')).toBe('px-4');
  });

  it('drops falsy values', () => {
    expect(cn('a', false, null, undefined, 'b')).toBe('a b');
  });

  it('supports conditional objects', () => {
    expect(cn('base', { active: true, hidden: false })).toBe('base active');
  });
});

describe('formatBytes', () => {
  it('formats zero and nullish input', () => {
    expect(formatBytes(0)).toBe('0 B');
    expect(formatBytes(null)).toBe('—');
    expect(formatBytes(undefined)).toBe('—');
  });

  it('formats each magnitude', () => {
    expect(formatBytes(512)).toBe('512 B');
    expect(formatBytes(1024)).toBe('1.0 KB');
    expect(formatBytes(1536)).toBe('1.5 KB');
    expect(formatBytes(1024 ** 2)).toBe('1.0 MB');
    expect(formatBytes(1024 ** 3)).toBe('1.0 GB');
    expect(formatBytes(1024 ** 4)).toBe('1.0 TB');
  });

  it('does not show a fractional byte count', () => {
    expect(formatBytes(999)).toBe('999 B');
  });

  it('honours the decimals argument', () => {
    expect(formatBytes(1536, 2)).toBe('1.50 KB');
  });
});

describe('formatDuration', () => {
  it('formats seconds, minutes, hours and days', () => {
    expect(formatDuration(0)).toBe('0s');
    expect(formatDuration(45)).toBe('45s');
    expect(formatDuration(90)).toBe('1m 30s');
    expect(formatDuration(3700)).toBe('1h 1m');
    expect(formatDuration(90000)).toBe('1d 1h');
  });

  it('treats nullish and negative input as zero', () => {
    expect(formatDuration(null)).toBe('0s');
    expect(formatDuration(-5)).toBe('0s');
  });
});

describe('formatPercent', () => {
  it('formats with the requested precision', () => {
    expect(formatPercent(42.567)).toBe('43%');
    expect(formatPercent(42.567, 1)).toBe('42.6%');
  });

  it('handles nullish input', () => {
    expect(formatPercent(null)).toBe('—');
  });
});

describe('humanize', () => {
  it('converts snake_case and kebab-case to sentence case', () => {
    expect(humanize('reverse_engineering')).toBe('Reverse engineering');
    expect(humanize('blue-team')).toBe('Blue team');
  });

  it('handles nullish input', () => {
    expect(humanize(null)).toBe('—');
    expect(humanize('')).toBe('—');
  });
});

describe('truncate', () => {
  it('leaves short strings alone', () => {
    expect(truncate('short', 10)).toBe('short');
  });

  it('truncates with an ellipsis', () => {
    expect(truncate('abcdefghij', 5)).toBe('abcd…');
  });
});

describe('stableHue', () => {
  it('is deterministic for the same input', () => {
    expect(stableHue('web')).toBe(stableHue('web'));
  });

  it('stays within the hue range', () => {
    for (const value of ['web', 'network', 'blue-team', '']) {
      const hue = stableHue(value);
      expect(hue).toBeGreaterThanOrEqual(0);
      expect(hue).toBeLessThan(360);
    }
  });
});
