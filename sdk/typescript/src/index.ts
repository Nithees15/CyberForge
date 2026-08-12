// SPDX-License-Identifier: GPL-3.0-only
// Copyright (C) 2026 Nithees Narendra S
// Part of CyberForge. See the LICENSE file for the full license text.

/**
 * CyberForge frontend plugin SDK.
 *
 * A plugin's frontend bundle imports from here to build pages, dashboard
 * widgets and themes that look and behave like first-party ones.
 *
 * The host exposes a runtime object on `window.__CYBERFORGE__` when the SPA
 * boots. `getHost()` returns it, giving a plugin authenticated API access, the
 * toast queue and navigation — without the plugin ever handling a token itself.
 *
 * @example
 * ```tsx
 * import { getHost, definePlugin, type PluginPageProps } from '@cyberforge/plugin-sdk';
 *
 * function HelloPage({ host }: PluginPageProps) {
 *   const [msg, setMsg] = useState('');
 *   useEffect(() => {
 *     host.api.get<{ message: string }>('/plugins/hello-cyberforge/hello')
 *       .then((r) => setMsg(r.message))
 *       .catch((e) => host.toast.error(e.message));
 *   }, [host]);
 *   return <p>{msg}</p>;
 * }
 *
 * export default definePlugin({
 *   slug: 'hello-cyberforge',
 *   pages: { HelloPage },
 * });
 * ```
 */

import type { ComponentType } from 'react';
import type { CurrentUser, ProblemDetail, SystemInfo } from '@cyberforge/shared-types';

export type * from '@cyberforge/shared-types';

// ========================================================== host runtime

/** Authenticated API client. Token handling and refresh are the host's job. */
export interface PluginApiClient {
  get<T>(path: string, params?: Record<string, unknown>): Promise<T>;
  post<T>(path: string, body?: unknown): Promise<T>;
  patch<T>(path: string, body?: unknown): Promise<T>;
  put<T>(path: string, body?: unknown): Promise<T>;
  delete<T>(path: string, params?: Record<string, unknown>): Promise<T>;
}

export interface PluginToastApi {
  success(message: string, description?: string): void;
  error(message: string, description?: string): void;
  warning(message: string, description?: string): void;
  info(message: string, description?: string): void;
}

export interface PluginNavigationApi {
  /** Navigate within the SPA. Paths are relative to the app root. */
  push(path: string): void;
  back(): void;
}

/**
 * The runtime handed to every plugin component.
 *
 * Deliberately narrow: a plugin gets API access, notifications, navigation and
 * read-only identity. It is not given the host's query client, router internals
 * or auth store, so a plugin cannot corrupt host state.
 */
export interface CyberForgeHost {
  version: string;
  apiBaseUrl: string;
  api: PluginApiClient;
  toast: PluginToastApi;
  navigate: PluginNavigationApi;
  /** The signed-in user, or null when unauthenticated. */
  user: CurrentUser | null;
  /** Permission check using the host's resolved permission set. */
  can(permission: string): boolean;
  system: SystemInfo | null;
  theme: 'dark' | 'light';
}

declare global {
  interface Window {
    __CYBERFORGE__?: CyberForgeHost;
  }
}

/**
 * Return the host runtime.
 *
 * Throws rather than returning undefined: a plugin rendered outside the host is
 * a programming error, and failing loudly at mount is far easier to diagnose
 * than a cascade of undefined-property errors later.
 */
export function getHost(): CyberForgeHost {
  const host = typeof window !== 'undefined' ? window.__CYBERFORGE__ : undefined;
  if (!host) {
    throw new Error(
      'CyberForge host runtime is unavailable. A plugin component can only be rendered ' +
        'inside the CyberForge application shell.',
    );
  }
  return host;
}

/** Non-throwing variant, for code that legitimately runs outside the shell. */
export function tryGetHost(): CyberForgeHost | null {
  return (typeof window !== 'undefined' ? window.__CYBERFORGE__ : undefined) ?? null;
}

// ======================================================== component props

export interface PluginPageProps {
  host: CyberForgeHost;
}

export interface PluginWidgetProps {
  host: CyberForgeHost;
  size: 'small' | 'medium' | 'large' | 'full';
}

export type PluginPageComponent = ComponentType<PluginPageProps>;
export type PluginWidgetComponent = ComponentType<PluginWidgetProps>;

// ============================================================ definition

export interface PluginDefinition {
  /** Must match the `slug` in `cyberforge.plugin.json`. */
  slug: string;
  /** Component name (from the manifest) → component. */
  pages?: Record<string, PluginPageComponent>;
  widgets?: Record<string, PluginWidgetComponent>;
  /** Called once after the host mounts the plugin. */
  onLoad?: (host: CyberForgeHost) => void | Promise<void>;
  onUnload?: () => void;
}

/**
 * Declare a frontend plugin.
 *
 * Identity function with a type annotation — its value is the compile-time
 * checking, which catches a component name that does not match the manifest.
 */
export function definePlugin(definition: PluginDefinition): PluginDefinition {
  return definition;
}

// ================================================================ errors

/** Structured API error. Mirrors the backend's RFC 9457 problem+json body. */
export class CyberForgeApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly problem: ProblemDetail;

  constructor(problem: ProblemDetail) {
    super(problem.detail || problem.title);
    this.name = 'CyberForgeApiError';
    this.status = problem.status;
    this.code = problem.code;
    this.problem = problem;
  }

  get isPermissionDenied(): boolean {
    return this.status === 403;
  }

  get isNotFound(): boolean {
    return this.status === 404;
  }

  get isConflict(): boolean {
    return this.status === 409;
  }
}

// =============================================================== helpers

/** Format a byte count for display. */
export function formatBytes(bytes: number, decimals = 1): string {
  if (!bytes) return '0 B';
  const units = ['B', 'KB', 'MB', 'GB', 'TB', 'PB'];
  const index = Math.min(Math.floor(Math.log(bytes) / Math.log(1024)), units.length - 1);
  const value = bytes / 1024 ** index;
  return `${index === 0 ? value : value.toFixed(decimals)} ${units[index]}`;
}

/** Format a duration in seconds as a compact human string. */
export function formatDuration(seconds: number): string {
  if (seconds < 60) return `${Math.round(seconds)}s`;
  if (seconds < 3600) return `${Math.floor(seconds / 60)}m`;
  if (seconds < 86400) return `${Math.floor(seconds / 3600)}h ${Math.floor((seconds % 3600) / 60)}m`;
  return `${Math.floor(seconds / 86400)}d ${Math.floor((seconds % 86400) / 3600)}h`;
}

export const PLUGIN_API_VERSION = '1.0';
