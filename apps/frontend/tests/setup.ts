// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

// Matchers are registered explicitly rather than via
// `@testing-library/jest-dom/vitest`. In an npm-workspaces layout jest-dom is
// hoisted to the root while vitest stays nested in this workspace, so that
// entry point cannot resolve `vitest` and fails at collection time. Extending
// `expect` directly sidesteps module resolution entirely.
import * as jestDomMatchers from '@testing-library/jest-dom/matchers';
import { cleanup } from '@testing-library/react';
import { afterEach, beforeEach, expect, vi } from 'vitest';

expect.extend(jestDomMatchers);

// jsdom implements neither of these, and components use both.
Object.defineProperty(window, 'matchMedia', {
  writable: true,
  value: (query: string) => ({
    matches: false,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(),
  }),
});

class ResizeObserverStub {
  observe(): void {}
  unobserve(): void {}
  disconnect(): void {}
}
globalThis.ResizeObserver = ResizeObserverStub as unknown as typeof ResizeObserver;

Element.prototype.scrollIntoView = vi.fn();

beforeEach(() => {
  // Each test starts from a clean storage and cookie jar so ordering cannot
  // leak state between them.
  window.localStorage.clear();
  document.cookie.split(';').forEach((entry) => {
    const name = entry.split('=')[0]?.trim();
    if (name) document.cookie = `${name}=;expires=Thu, 01 Jan 1970 00:00:00 GMT;path=/`;
  });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});
