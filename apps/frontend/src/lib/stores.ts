// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * Client-side UI state (ADR-0014).
 *
 * Server data lives in TanStack Query. Only genuinely local state lives here:
 * the auth session, theme, sidebar collapse, command-palette visibility and the
 * toast queue. Keeping the split strict is what stops cache and store drifting
 * out of sync.
 */

import type { CurrentUser } from '@cyberforge/shared-types';
import { create } from 'zustand';

import { api } from './api-client';

// ================================================================ auth

interface AuthState {
  user: CurrentUser | null;
  /** Kept in memory only — never persisted (ADR-0006). */
  accessToken: string | null;
  /** True until the initial session probe finishes, so routes don't flash. */
  isInitializing: boolean;
  permissions: Set<string>;

  setSession: (user: CurrentUser, accessToken: string) => void;
  setUser: (user: CurrentUser) => void;
  clearSession: () => void;
  finishInitializing: () => void;
  can: (permission: string) => boolean;
  canAny: (permissions: string[]) => boolean;
}

export const useAuthStore = create<AuthState>((set, get) => ({
  user: null,
  accessToken: null,
  isInitializing: true,
  permissions: new Set<string>(),

  setSession: (user, accessToken) => {
    api.setAccessToken(accessToken);
    set({
      user,
      accessToken,
      permissions: new Set(user.permissions),
      isInitializing: false,
    });
  },

  setUser: (user) => set({ user, permissions: new Set(user.permissions) }),

  clearSession: () => {
    api.setAccessToken(null);
    set({ user: null, accessToken: null, permissions: new Set(), isInitializing: false });
  },

  finishInitializing: () => set({ isInitializing: false }),

  can: (permission) => get().permissions.has(permission),

  canAny: (permissions) => {
    const granted = get().permissions;
    return permissions.some((permission) => granted.has(permission));
  },
}));

// =============================================================== theme

export type Theme = 'dark' | 'light';

const THEME_STORAGE_KEY = 'cyberforge.theme';

function readStoredTheme(): Theme {
  if (typeof window === 'undefined') return 'dark';
  try {
    const stored = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (stored === 'light' || stored === 'dark') return stored;
    return window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
  } catch {
    return 'dark';
  }
}

function applyTheme(theme: Theme): void {
  if (typeof document === 'undefined') return;
  document.documentElement.setAttribute('data-theme', theme);
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, theme);
  } catch {
    /* storage unavailable — the theme still applies for this session */
  }
}

interface ThemeState {
  theme: Theme;
  setTheme: (theme: Theme) => void;
  toggleTheme: () => void;
}

export const useThemeStore = create<ThemeState>((set, get) => ({
  theme: readStoredTheme(),
  setTheme: (theme) => {
    applyTheme(theme);
    set({ theme });
  },
  toggleTheme: () => get().setTheme(get().theme === 'dark' ? 'light' : 'dark'),
}));

// ================================================================= UI

const SIDEBAR_STORAGE_KEY = 'cyberforge.sidebar-collapsed';

function readSidebarCollapsed(): boolean {
  if (typeof window === 'undefined') return false;
  try {
    return window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === 'true';
  } catch {
    return false;
  }
}

interface UiState {
  sidebarCollapsed: boolean;
  /** Separate from `sidebarCollapsed`: the mobile drawer is a different affordance. */
  mobileNavOpen: boolean;
  commandPaletteOpen: boolean;

  toggleSidebar: () => void;
  setMobileNavOpen: (open: boolean) => void;
  setCommandPaletteOpen: (open: boolean) => void;
  toggleCommandPalette: () => void;
}

export const useUiStore = create<UiState>((set, get) => ({
  sidebarCollapsed: readSidebarCollapsed(),
  mobileNavOpen: false,
  commandPaletteOpen: false,

  toggleSidebar: () => {
    const next = !get().sidebarCollapsed;
    try {
      window.localStorage.setItem(SIDEBAR_STORAGE_KEY, String(next));
    } catch {
      /* ignore */
    }
    set({ sidebarCollapsed: next });
  },

  setMobileNavOpen: (mobileNavOpen) => set({ mobileNavOpen }),
  setCommandPaletteOpen: (commandPaletteOpen) => set({ commandPaletteOpen }),
  toggleCommandPalette: () => set({ commandPaletteOpen: !get().commandPaletteOpen }),
}));

// ============================================================== toasts

export type ToastLevel = 'success' | 'error' | 'warning' | 'info';

export interface Toast {
  id: string;
  level: ToastLevel;
  title: string;
  description?: string | undefined;
  /** Milliseconds before auto-dismiss. Errors default to staying put. */
  duration: number;
  /** How many identical messages this one stands for. */
  count: number;
}

/**
 * The most toasts kept on screen at once.
 *
 * Errors never auto-dismiss, and background refetches fail on a timer — so with
 * the backend down the dashboard's 15-second poll filled the viewport bottom-up
 * with identical cards until the oldest scrolled off the top of the window,
 * where they could no longer be reached to dismiss.
 */
const MAX_TOASTS = 5;

interface ToastState {
  toasts: Toast[];
  //: `count` is derived by the store when a message repeats, never supplied.
  push: (toast: Omit<Toast, 'id' | 'duration' | 'count'> & { duration?: number }) => string;
  dismiss: (id: string) => void;
  clear: () => void;
}

let toastCounter = 0;

export const useToastStore = create<ToastState>((set) => ({
  toasts: [],

  push: ({ level, title, description, duration }) => {
    toastCounter += 1;
    const id = `toast-${toastCounter}`;
    // Errors persist until dismissed: an error that vanishes before it is read
    // is worse than no error at all.
    const resolvedDuration = duration ?? (level === 'error' ? 0 : 5000);

    set((state) => {
      // Collapse a repeat of the same message into a count. A failing poll
      // says the same thing every 15 seconds; five hundred copies of it are
      // no more informative than one, and they bury everything else.
      const existing = state.toasts.find(
        (entry) =>
          entry.level === level && entry.title === title && entry.description === description,
      );
      if (existing) {
        return {
          toasts: state.toasts.map((entry) =>
            entry.id === existing.id ? { ...entry, count: entry.count + 1 } : entry,
          ),
        };
      }

      const next = [
        ...state.toasts,
        { id, level, title, description, duration: resolvedDuration, count: 1 },
      ];
      // Drop the oldest rather than the newest: the most recent message is the
      // one describing what the user just did.
      return { toasts: next.slice(-MAX_TOASTS) };
    });
    return id;
  },

  dismiss: (id) => set((state) => ({ toasts: state.toasts.filter((t) => t.id !== id) })),

  clear: () => set({ toasts: [] }),
}));

/** Imperative toast API for use outside React components. */
export const toast = {
  success: (title: string, description?: string) =>
    useToastStore.getState().push({ level: 'success', title, description }),
  error: (title: string, description?: string) =>
    useToastStore.getState().push({ level: 'error', title, description }),
  warning: (title: string, description?: string) =>
    useToastStore.getState().push({ level: 'warning', title, description }),
  info: (title: string, description?: string) =>
    useToastStore.getState().push({ level: 'info', title, description }),
};
